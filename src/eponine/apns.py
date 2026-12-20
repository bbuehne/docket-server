"""Notifications to a native iPhone or iPad app, through Apple's push service.

Only the holder of an app's push key can notify that app, so a server that
notifies a native app is configured with its owner's Apple key: the .p8 file,
its key id, the team id, and the app's bundle id. A server without them
offers no native notifications; the docket page's web notifications still
work.

Each request carries a token the server signs with that key (ES256, Apple's
only choice), made afresh every 40 minutes: Apple refuses one over an hour
old and one replaced more often than every 20 minutes. A device token Apple
says is gone (410, or 400 with a bad-token reason) is dropped.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jwt

log = logging.getLogger(__name__)

HOSTS = {'production': 'https://api.push.apple.com', 'sandbox': 'https://api.sandbox.push.apple.com'}
#: How long a provider token is used before a fresh one is made.
TOKEN_LIFETIME = 40 * 60
#: Apple's reasons for a device token that will never work again.
GONE_REASONS = {'BadDeviceToken', 'Unregistered', 'DeviceTokenNotForTopic'}
TOKEN_PATTERN = re.compile(r'^[0-9a-fA-F]{64,200}$')


@dataclass
class ApnsSender:
    """Sends to Apple. `post` sends one request (URL, headers, JSON body) and
    returns (status, reason): by default over HTTP/2 with httpx2, replaceable
    in tests."""

    key: str
    key_id: str
    team_id: str
    topic: str
    post: Callable[[str, dict[str, str], bytes], tuple[int, str]] | None = None
    now: Callable[[], float] = time.time
    _token: tuple[float, str] | None = field(default=None, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def __post_init__(self) -> None:
        for name, value, size in (('key id', self.key_id, 10), ('team id', self.team_id, 10)):
            if not re.fullmatch(r'[A-Z0-9]{%d}' % size, value):
                raise ValueError(f'the Apple {name} is {size} capital letters and digits')
        if not re.fullmatch(r'[A-Za-z0-9.-]+', self.topic):
            raise ValueError("the app's bundle id is letters, digits, dots and hyphens")
        if 'PRIVATE KEY' not in self.key:
            raise ValueError('the Apple key should be the .p8 file, starting -----BEGIN PRIVATE KEY-----')
        if self.post is None:
            self.post = _http2_post()

    @classmethod
    def from_file(cls, key_file: str | Path, key_id: str, team_id: str, topic: str) -> ApnsSender:
        return cls(Path(key_file).read_text(encoding='utf-8'), key_id.strip(), team_id.strip(), topic.strip())

    def token(self) -> str:
        with self._lock:
            now = self.now()
            if self._token is None or now - self._token[0] >= TOKEN_LIFETIME:
                signed = jwt.encode({'iss': self.team_id, 'iat': int(now)}, self.key, algorithm='ES256',
                                    headers={'kid': self.key_id})
                self._token = (now, signed)
            return self._token[1]

    def send(self, device_token: str, environment: str, title: str, body: str,
             extra: dict[str, Any] | None = None, category: str | None = None, badge: int | None = None) -> str:
        """Sends one notification. `extra` sits beside `aps` at the top level
        (the app reads `target` and `items` there to open the item).
        `category` goes in `aps`: the app shows its own controls for a
        category it registered. Returns 'sent', 'gone' (drop the device) or
        'failed' (keep it; try again next time)."""
        aps: dict[str, Any] = {'alert': {'title': title, 'body': body}, 'sound': 'default', 'thread-id': 'docket'}
        if category is not None:
            aps['category'] = category
        if badge is not None:
            aps['badge'] = badge
        payload = {'aps': aps, 'url': '/docket'} | (extra or {})
        return self._post(device_token, environment, payload, '10')

    def send_badge(self, device_token: str, environment: str, badge: int) -> str:
        """Only the app icon's badge, with nothing shown or heard."""
        return self._post(device_token, environment, {'aps': {'badge': badge}}, '5')

    def _post(self, device_token: str, environment: str, payload: dict[str, Any], priority: str) -> str:
        headers = {'authorization': f'bearer {self.token()}', 'apns-topic': self.topic, 'apns-push-type': 'alert',
                   'apns-priority': priority, 'apns-expiration': str(int(self.now()) + 12 * 3600)}
        url = f'{HOSTS[environment]}/3/device/{device_token}'
        assert self.post is not None
        try:
            status, reason = self.post(url, headers, json.dumps(payload).encode('utf-8'))
        except Exception as error:  # noqa: BLE001 - Apple's trouble must not reach the session
            log.warning('APNs: %s', type(error).__name__)
            return 'failed'
        if status == 200:
            return 'sent'
        if status == 410 or (status == 400 and reason in GONE_REASONS):
            return 'gone'
        log.warning('APNs answered %s %s', status, reason)
        return 'failed'


def _http2_post() -> Callable[[str, dict[str, str], bytes], tuple[int, str]]:
    import httpx2

    client = httpx2.Client(http2=True, timeout=10)

    def post(url: str, headers: dict[str, str], body: bytes) -> tuple[int, str]:
        answer = client.post(url, headers=headers, content=body)
        reason = ''
        if answer.status_code != 200:
            try:
                reason = str(answer.json().get('reason', ''))
            except ValueError:
                reason = ''
        return answer.status_code, reason

    return post


def is_device_token(value: Any) -> bool:
    return isinstance(value, str) and bool(TOKEN_PATTERN.match(value))
