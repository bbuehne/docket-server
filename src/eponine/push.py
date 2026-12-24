"""Web notifications: telling a person's devices that something waits.

A device subscribes through its browser's push service (Google's for Chrome,
Mozilla's for Firefox, Apple's for Safari, Microsoft's for Edge). The server
then sends each message encrypted to that device alone, signed with the
server's own VAPID key, so the push service carries it without reading it.

Two things keep this safe:

- **Only real push services.** A subscription names an address the server
  will send to. Left open, a client could aim the server at addresses inside
  its own network; so an address must be HTTPS at one of the push services
  browsers use.
- **No question text unless asked.** A notification shows on a lock screen.
  By default it says only that something waits; a device shows the question
  itself only if its person turned that on.
"""

from __future__ import annotations

import base64
import json
import logging
import threading
from collections.abc import Callable, Iterable
from typing import Any
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from .settings import env
from .store import Store

log = logging.getLogger(__name__)

#: The push services browsers use, by the end of their host names.
PUSH_SERVICES = (
    'fcm.googleapis.com',               # Chrome, and Chromium-based browsers
    'android.googleapis.com',           # Chrome, older subscriptions
    'push.services.mozilla.com',        # Firefox
    'push.apple.com',                   # Safari, and pages on an iPhone's home screen
    'notify.windows.com',               # Edge
)
#: How long a push service keeps a message for a device that is offline.
TTL = 12 * 3600


def is_push_service(endpoint: str) -> bool:
    try:
        parts = urlsplit(endpoint)
        host, port = (parts.hostname or '').lower(), parts.port
    except ValueError:  # Not an address at all, or no such port.
        return False
    return (parts.scheme == 'https' and port in (None, 443) and not parts.username
            and any(host == service or host.endswith('.' + service) for service in PUSH_SERVICES))


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def _new_vapid_key() -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    return _b64(key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))


#: What each kind of notification is about, as its title says it, and what it
#: says on a locked screen without the item's words. The server only carries
#: them; the title names the purpose, never the server.
PURPOSES: dict[str, tuple[str, str]] = {
    # A session's items: titled with the name its service registered (see
    # what_waits's `service`); the lock-screen words depend on the items.
    'docket': ('', ''),
    'stakeholder-question': ('Stakeholder question', 'A question about what to build waits for your answer.'),
    'stakeholder-answer': ('Stakeholder answer', 'A stakeholder answered your question.'),
    'stakeholder-draft': ('Stakeholder question to send', 'A stakeholder question waits for you to send it.'),
    # The server's own words, with nothing private in them: always shown.
    'backup': ('Backup warning', ''),
    'files': ('Stored files', ''),
}


def what_waits(items: list[dict[str, Any]], where: str, show_text: bool, target: str | None = None,
               purpose: str = 'docket', service: str | None = None) -> dict[str, Any]:
    """What a notification says. Without the person's say-so, no item's words.
    Its title says what it is about: for a session's items, the name its
    service registered (`service`, such as Docket); for Eponine's own
    features, PURPOSES. Never Eponine's own name.

    `target` and `items` name the session and the waiting items by their ids,
    so a tapped notification can open what it is about. The ids are opaque and
    say nothing of the question, so they go whatever show_text says."""
    count = len(items)
    title, plain = PURPOSES[purpose]
    if purpose in ('backup', 'files'):
        # Not about anything in the docket, so it opens nothing there, and its
        # own tag keeps it from taking the place of a notice that is.
        return {'title': title, 'body': str(items[0]['title'])[:300], 'url': '/docket', 'tag': purpose}
    title = title or service or 'New items'
    if show_text:
        first = str(items[0].get('title', ''))
        body = f'{where}: {first}' + ('' if count == 1 else f' (and {count - 1} more)')
    elif plain:
        body = plain
    elif count == 1:
        body = 'A task waits for you.' if items[0].get('kind') == 'task' else 'A question waits for you.'
    else:
        body = f'{count} things wait for you.'
    # What a click opens: the one thing it is about, else the docket.
    opens = ''
    if count == 1:
        opens = f"#i/{target}/{items[0]['id']}" if target is not None else f"#{items[0]['id']}"
    message: dict[str, Any] = {'title': title, 'body': body[:300], 'url': f'/docket{opens}', 'tag': 'docket'}
    if target is not None:
        message |= {'target': target, 'items': [str(item['id']) for item in items]}
    return message


#: The notification category of one session item, which a native app can
#: answer from the notification itself (`aps.category`).
ITEM_CATEGORY = 'docket.item'

#: The scale a device's threshold and an item's priority share.
LEVELS = ('low', 'medium', 'high', 'blocked')


def level_of(item: dict[str, Any]) -> int:
    """Where an item stands on the scale: blocking is the top; else its
    priority, and a missing or unknown one counts as medium."""
    meta = item.get('meta') or {}
    if meta.get('ifUnanswered') == 'blocked':
        return LEVELS.index('blocked')
    priority = meta.get('priority')
    return LEVELS.index(priority) if priority in LEVELS[:3] else LEVELS.index('medium')


def notifies(item: dict[str, Any], notify_at: str | None) -> bool:
    """Whether an item reaches a device's threshold. Every item still shows
    in the queue; this decides only which ones notify."""
    threshold = notify_at if notify_at in LEVELS else 'medium'
    return level_of(item) >= LEVELS.index(threshold)


def badge_for(row: Any, counts: dict[str, int]) -> int | None:
    """What a device's badge shows, by its setting; None when it shows none.
    A device that turned it off is set to 0 once, which clears the icon."""
    setting = (row['badge'] if 'badge' in row.keys() else None) or 'all'
    if setting == 'off':
        return 0
    return {'all': counts['question'] + counts['task'], 'questions': counts['question'],
            'tasks': counts['task']}[setting]


#: How long after a notification fails it is tried again, in seconds: a push
#: service's trouble is usually over in moments, else in minutes.
RETRY_AFTER = (30.0, 300.0, 1800.0)


class Pusher:
    """Sends a person's notifications. `send` is pywebpush's webpush, or a
    stand-in for tests."""

    def __init__(self, store: Store, send: Callable[..., Any] | None = None, contact: str | None = None,
                 apns: Any = None, later: Callable[[float, Callable[[], Any]], Any] | None = None) -> None:
        self.store = store
        #: Does something after so many seconds; replaceable in tests.
        self.later = later or self._later
        self._waiting: set[threading.Timer] = set()
        self._closed = False
        #: An ApnsSender when this server notifies a native app; None otherwise.
        self.apns = apns
        #: Who the push services may contact about this server's messages
        #: (the VAPID `sub`): EPONINE_PUSH_CONTACT, a mailto: or https: address;
        #: else the server's own https address; else a placeholder.
        self.contact = contact or env('PUSH_CONTACT') or None
        if send is None:
            from pywebpush import webpush

            send = webpush
        self.send = send

    def _later(self, seconds: float, do: Callable[[], Any]) -> None:
        def run() -> None:
            self._waiting.discard(timer)
            if not self._closed:
                try:
                    do()
                except Exception:
                    log.exception('trying a notification again failed')

        timer = threading.Timer(seconds, run)
        timer.daemon = True
        self._waiting.add(timer)
        timer.start()

    def close(self) -> None:
        """The server is stopping: what waits to be tried again is let go."""
        self._closed = True
        for timer in list(self._waiting):
            timer.cancel()

    def still_waiting(self, person_id: int, items: list[dict[str, Any]], target: str | None) -> list[dict[str, Any]]:
        """Those of a target's items that still wait for an answer, as they are
        now: what is worth telling of when a notification is tried again. None
        of them if the person may no longer answer them, or muted them."""
        if target is None:
            return items
        row = self.store.target(target)
        if row is None or person_id not in self.store.to_notify(row):
            return []
        now = {item['id']: item for item in self.store.items_of(target)}
        return [now[item['id']] for item in items if item['id'] in now and now[item['id']]['status'] == 'open'
                and self.store.unsettled_response_for(target, item['id']) is None]

    def notify_apps(self, person_id: int, waiting: list[dict[str, Any]], where: str,
                    target: str | None = None, purpose: str = 'docket', service: str | None = None,
                    only: set[str] | None = None, failed: set[str] | None = None) -> int:
        """The same notification to the person's native apps, through Apple."""
        if self.apns is None:
            return 0
        sent = 0
        for row in self.store.apns_devices_of(person_id):
            device = f"apns:{row['token']}"
            chosen = self.for_device(device, row, waiting, target) if only is None or device in only else []
            if not chosen:
                continue
            message = what_waits(chosen, where, bool(row['show_text']), target, purpose, service)
            opens = {name: message[name] for name in ('target', 'items') if name in message}
            # About one item of a session: the app can offer its options on
            # the notification itself, fetching the item and sending the
            # answer with its own key. Several items, or a stakeholder notice,
            # just open the app.
            category = ITEM_CATEGORY if purpose == 'docket' and target is not None and len(chosen) == 1 else None
            badge = badge_for(row, self.store.unanswered(person_id))
            result = self.apns.send(row['token'], row['environment'], message['title'], message['body'], opens,
                                    category, badge)
            if result == 'sent' and badge is not None:
                self.store.note_badge(row['token'], badge)
            if result == 'gone':
                self.store.drop_apns_device(row['token'])
            if result == 'failed':
                self.not_told(device, target, chosen, failed)
            sent += result == 'sent'
        return sent

    def for_device(self, device: str, row: Any, items: list[dict[str, Any]], target: str | None) -> list[dict[str, Any]]:
        """The items a device is to be told of now: those at or above its
        threshold that it hasn't been told of before. So an item raised past
        the threshold notifies once, then, and never twice."""
        notify_at = row['notify_at'] if 'notify_at' in row.keys() else None
        chosen = [item for item in items if notifies(item, notify_at)]
        if target is None:
            return chosen
        return [item for item in chosen if self.store.first_notice(device, target, str(item['id']))]

    def not_told(self, device: str, target: str | None, items: list[dict[str, Any]], failed: set[str] | None) -> None:
        """A notification that failed told the device nothing: noted, to be
        tried again."""
        if target is not None:
            self.store.unnotice(device, target, [str(item['id']) for item in items])
        if failed is not None:
            failed.add(device)

    def update_badges(self, person_ids: Iterable[int]) -> int:
        """Brings each native app's badge up to date, for each person: only
        where the count changed since the device was last told, and with
        nothing shown or heard. Returns how many were sent."""
        if self.apns is None:
            return 0
        sent = 0
        for person_id in set(person_ids):
            counts = None
            for row in self.store.apns_devices_of(person_id):
                counts = counts or self.store.unanswered(person_id)
                badge = badge_for(row, counts)
                last = row['last_badge'] if 'last_badge' in row.keys() else None
                if badge is None or badge == last:
                    continue
                result = self.apns.send_badge(row['token'], row['environment'], badge)
                if result == 'gone':
                    self.store.drop_apns_device(row['token'])
                elif result == 'sent':
                    self.store.note_badge(row['token'], badge)
                    sent += 1
        return sent

    def private_key(self) -> str:
        return self.store.setting('vapid_private_key', _new_vapid_key)

    def public_key(self) -> str:
        """The applicationServerKey a browser subscribes with."""
        raw = base64.urlsafe_b64decode(self.private_key() + '=' * (-len(self.private_key()) % 4))
        key = serialization.load_der_private_key(raw, password=None)
        assert isinstance(key, ec.EllipticCurvePrivateKey)
        return _b64(key.public_key().public_bytes(serialization.Encoding.X962,
                                                  serialization.PublicFormat.UncompressedPoint))

    def notify(self, person_id: int, items: Iterable[dict[str, Any]], where: str, target: str | None = None,
               purpose: str = 'docket', service: str | None = None, only: set[str] | None = None, tries: int = 0,
               still: Callable[[], bool] | None = None) -> int:
        """Tells each of the person's subscribed devices that items wait.
        A subscription the push service says is gone is dropped. Devices it
        failed to reach (`only` those, the next time) are tried again after
        each of RETRY_AFTER, of what still waits then; for what is no session's
        item, `still` says whether it does. Returns how many were sent."""
        if tries and still is not None and not still():
            return 0
        waiting = list(items)
        if not waiting:
            return 0
        failed: set[str] = set()
        sent = self.notify_apps(person_id, waiting, where, target, purpose, service, only, failed)
        sent += self._notify_browsers(person_id, waiting, where, target, purpose, service, only, failed)
        if failed and tries < len(RETRY_AFTER):
            self.later(RETRY_AFTER[tries], lambda: self.notify(
                person_id, self.still_waiting(person_id, waiting, target), where, target, purpose, service, failed, tries + 1,
                still))
        return sent

    def _notify_browsers(self, person_id: int, waiting: list[dict[str, Any]], where: str, target: str | None,
                         purpose: str, service: str | None, only: set[str] | None, failed: set[str]) -> int:
        """The same notification to the person's browsers, by Web Push."""
        # Vapid02 signs as RFC 8292 says (Authorization: vapid t=..., k=...),
        # which every current push service takes; Vapid01 is an older draft.
        from py_vapid import Vapid02
        from pywebpush import WebPushException

        sent = 0
        if not self.store.subscriptions_of(person_id):
            return sent
        vapid = Vapid02.from_der(self.private_key().encode('ascii'))
        for row in self.store.subscriptions_of(person_id):
            if not is_push_service(row['endpoint']):
                self.store.drop_subscription(row['endpoint'])
                continue
            device = f"web:{row['endpoint']}"
            chosen = self.for_device(device, row, waiting, target) if only is None or device in only else []
            if not chosen:
                continue
            message = what_waits(chosen, where, bool(row['show_text']), target, purpose, service)
            contact = self.contact or (row['origin'] if row['origin'].startswith('https://') else
                                       'mailto:eponine@localhost')
            try:
                self.send(
                    subscription_info={'endpoint': row['endpoint'], 'keys': {'p256dh': row['p256dh'], 'auth': row['auth']}},
                    data=json.dumps(message), vapid_private_key=vapid, vapid_claims={'sub': contact},
                    ttl=TTL, timeout=10,
                )
                sent += 1
            except WebPushException as error:
                if error.status_code in (404, 410):
                    self.store.drop_subscription(row['endpoint'])
                else:
                    self.not_told(device, target, chosen, failed)
                    log.warning('push to %s failed: %s', urlsplit(row['endpoint']).hostname, error.status_code)
            except Exception as error:  # noqa: BLE001 - a push service's trouble must not reach the session
                self.not_told(device, target, chosen, failed)
                log.warning('push to %s failed: %s', urlsplit(row['endpoint']).hostname, type(error).__name__)
        return sent
