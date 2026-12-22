"""The HTTP API.

Two kinds of caller, told apart by their key. A **target** (a CC-Docket
session, another tool) connects, sends its queue, holds a request open for
responses, and reports what it made of each. A **client** (a phone page, a
desktop app, a dashboard) lists its person's targets, streams their changes, responds,
and settles what was held for review. A key acts for one person and never
reaches another person's targets.
"""

# No `from __future__ import annotations` here: FastAPI reads these hooks'
# parameter types at run time, and several name functions local to create_app.
import asyncio
import contextlib
from concurrent.futures import ThreadPoolExecutor
import json
import functools
import hashlib
import ipaddress
import logging
import posixpath
import re
import secrets
import threading
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from importlib import resources
from pathlib import Path, PurePosixPath
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, Cookie, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse

from .access import HEADER as ACCESS_HEADER
from .access import AccessGate, AccessUnavailable
from .backup import backup, is_due
from .hub import Hub
from .oidc import OidcProvider, OidcUnavailable
from .discord import DiscordNotices, is_webhook
from .push import Pusher, is_push_service, level_of
from .signing import fingerprint_of, public_key_of, signed_text, verifies
from .store import project_of, same_project
from .models import Response as ResponseOut
from .models import (API, Connected, ConnectIn, DeviceDecided, DecisionsSeen, DecisionsSeenIn, Devices, Muted, MuteIn,
                     StakeholderAnswerIn,
                     StakeholderDecideIn, StakeholderEditIn, StakeholderQuestion, StakeholderQuestionIn,
                     StakeholderQuestions, StakeholderSettings, StakeholderSettingsIn, DeviceDecideIn, DeviceRequest, DeviceStarted,
                     DeviceStartIn, DeviceToken, DeviceTokenIn, Ended, Health, Hello, KeyIssued, KeyNewIn, KeyRevoked,
                     ApnsDeviceIn, ApnsDeviceRemoveIn, Keys, Me, OutcomeIn, OutcomeTaken, SigningKey, SigningKeyIn, PushKey, PushSubscribed, PushSubscribeIn, PushUnsubscribeIn,
                     QueueIn, QueueTaken, RespondIn, ResolveIn, Responses, Settings, SettingsIn, SignedIn, SignInIn,
                     SignInMethods, Share, ShareIn, Shares, Team, TeamMemberIn, TeamRemoveIn, TeamRetentionIn, Teams,
                     Targets)
from .store import Key, Store

VERSION = '0.1.0'

log = logging.getLogger(__name__)

#: The longest a target's request is held. Cloudflare ends a request after
#: about 100 seconds, so a target asks again well before that.
MAX_WAIT = 90.0
#: A response delivered this long ago with no outcome is offered again: the
#: target most likely lost it. Targets skip a response id they have seen.
REDELIVER_AFTER = 120.0
#: A response's states while it is still open: not yet settled.
OPEN = ('pending', 'delivered')
MAX_BODY = 1024 * 1024
RATE_PER_MINUTE = 240
HEARTBEAT = 25.0
PURGE_EVERY = 3600.0

#: The cookie a signed-in browser holds its key in.
COOKIE = 'docket_key'
#: How long a browser stays signed in.
BROWSER_DAYS = 30
#: Failed sign-ins allowed per address in SIGN_IN_WINDOW seconds; and per name,
#: from every address together. The second is much higher, and doesn't stop an
#: address its person has signed in from: else anyone could lock anyone out.
SIGN_IN_FAILURES = 10
SIGN_IN_FAILURES_PER_NAME = 100
SIGN_IN_WINDOW = 15 * 60
#: Calls allowed per address per minute to what needs no key: signing in,
#: and a machine starting or polling a device code.
OPEN_PER_MINUTE = 30
#: How long a device code waits for its person, and how often to poll.
DEVICE_LIFETIME = 600
DEVICE_INTERVAL = 5


def create_app(db_path: str | Path, now: Callable[[], float] = time.time, access: AccessGate | None = None,
               behind_proxy: bool = False, pusher: Pusher | None = None, oidc: OidcProvider | None = None,
               discord: DiscordNotices | None = None, backups: str | Path | None = None,
               cloudflare: bool = False) -> FastAPI:
    """`behind_proxy`: every request comes through a proxy or tunnel that
    names the real caller in a header, so that header is trusted for the
    caller's address (the limits on attempts are per caller). `backups`: a
    folder to copy the database into once a day. `cloudflare`: requests come
    through Cloudflare, whose own header then names the caller; with `access`
    they always do."""
    store = Store(db_path, now=now)
    store.rename_browser_keys(browser_name)
    push = pusher or Pusher(store)
    notices = discord or DiscordNotices()
    push.store = store
    hub = Hub()
    # Badge-only updates to native apps, one at a time, off the request: Apple
    # may be slow, and a session's call must never wait on it.
    badge_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='badges')
    spent: dict[int, list[float]] = defaultdict(list)
    failures: dict[str, list[float]] = defaultdict(list)
    knocks: dict[str, list[float]] = defaultdict(list)
    signed_in_from: set[tuple[str, str]] = set()
    through_cloudflare = cloudflare or access is not None
    # Held from looking at an item to acting on what was seen, so that two
    # answers, or an answer and a new queue, can't each miss the other.
    deciding = threading.RLock()

    def caller_address(request: Request) -> str:
        return address_of(request, behind_proxy, through_cloudflare)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async def purge_now_and_then() -> None:
            while True:
                # One failure (a locked database, a full disk) is said and
                # left: the next round tries again.
                try:
                    store.purge()
                    badges_later(store.people_with_apps())  # Sessions taken for ended no longer count.
                except Exception:
                    log.exception('cleaning up failed')
                try:
                    if backups is not None and is_due(backups):
                        await asyncio.to_thread(backup, db_path, backups)
                except Exception:
                    log.exception('backing up to %s failed', backups)
                await asyncio.sleep(PURGE_EVERY)

        task = asyncio.create_task(purge_now_and_then())
        try:
            yield
            badge_pool.shutdown(wait=True)
        finally:
            task.cancel()
            push.close()
            store.close()

    app = FastAPI(title='Eponine', version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store
    app.state.badge_pool = badge_pool
    app.state.hub = hub

    app.add_middleware(BodyCap)

    # -- who is calling -------------------------------------------------------

    def caller(request: Request, authorization: Annotated[str | None, Header()] = None,
               docket_key: Annotated[str | None, Cookie()] = None) -> Key:
        if authorization is not None and authorization.startswith('Bearer '):
            secret = authorization.removeprefix('Bearer ').strip()
        elif docket_key:
            # A cookie goes with every request the browser makes to this
            # server, including ones another site starts. So a change made
            # with one must come from this server's own page.
            if request.method not in ('GET', 'HEAD') and not same_origin(request):
                raise HTTPException(403, 'a change made with a sign-in cookie must come from this server\'s own page')
            secret = docket_key
        else:
            raise HTTPException(401, 'a key is needed: Authorization: Bearer <key>, or sign in')
        key = store.key_for(secret)
        if key is None:
            raise HTTPException(401, 'unknown, revoked or expired key')
        stamps = [at for at in spent[key.id] if at > time.monotonic() - 60]
        if len(stamps) >= RATE_PER_MINUTE:
            raise HTTPException(429, 'too many requests: slow down')
        stamps.append(time.monotonic())
        spent[key.id] = stamps
        return key

    def as_target(key: Annotated[Key, Depends(caller)]) -> Key:
        if key.kind != 'session':
            raise HTTPException(403, 'this needs a session key')
        return key

    def seeing(key: Annotated[Key, Depends(caller)]) -> Key:
        if key.kind != 'client' or 'see' not in key.scopes:
            raise HTTPException(403, 'this needs a client key that can see')
        return key

    def answering(key: Annotated[Key, Depends(caller)]) -> Key:
        if key.kind != 'client' or 'answer' not in key.scopes:
            raise HTTPException(403, 'this key cannot answer')
        return key

    def knock(request: Request) -> None:
        """A limit on calls that need no key, per address."""
        who = caller_address(request)
        recent = [at for at in knocks[who] if at > time.monotonic() - 60]
        if len(recent) >= OPEN_PER_MINUTE:
            raise HTTPException(429, 'too many requests: slow down')
        recent.append(time.monotonic())
        knocks[who] = recent

    def managing(key: Annotated[Key, Depends(caller)]) -> Key:
        """Keys are managed only with a key that may see and answer: a
        signed-in browser, or a desktop app. One that only sees, such as a
        dashboard's, can't make or take away keys."""
        if key.kind != 'client' or not {'see', 'answer'} <= key.scopes:
            raise HTTPException(403, 'managing keys needs a key that can see and answer, such as a signed-in browser')
        return key

    def key_view(row: Any, current: Key) -> dict[str, Any]:
        return {
            'id': row['id'], 'label': row['label'], 'kind': row['kind'],
            'scopes': [scope for scope in row['scopes'].split(',') if scope],
            'createdAt': row['created_at'], 'lastUsedAt': row['last_used_at'], 'expiresAt': row['expires_at'],
            'revokedAt': row['revoked_at'], 'isThisKey': row['id'] == current.id,
        }

    def items_with_answers(target_id: str) -> list[dict[str, Any]]:
        return [{**item, 'response': store.unsettled_response_for(target_id, item['id'])}
                for item in store.items_of(target_id)]

    def owned_target(target_id: str, key: Key) -> Any:
        target = store.target(target_id)
        # Someone else's target answers as missing, not as forbidden: a key
        # learns nothing about what other people have.
        if target is None or target['person_id'] != key.person_id:
            raise HTTPException(404, 'no such target')
        return target

    def visible_target(target_id: str, key: Key) -> tuple[Any, dict[str, Any]]:
        """A target this key's person may see, as owner or through a share,
        and what they may do with it. Anything else answers as missing."""
        target = store.target(target_id)
        access = None if target is None else store.access_to(target, key.person_id)
        if target is None or access is None:
            raise HTTPException(404, 'no such target')
        return target, access

    def view_for(target: Any, access: dict[str, Any]) -> dict[str, Any]:
        """A target as a person sees it. Someone it is shared with sees the
        project's name and its owner, never the owner's machine or folders."""
        view = target_view(target)
        if access['role'] == 'owner':
            return view
        name = (store_project_name(target) or target['name'])
        return {**view, 'cwd': name, 'root': name, 'repoRoot': None, 'project': name, 'machine': access['owner'],
                'owner': access['owner'], 'access': 'answer' if access['answer'] else 'see',
                'muted': bool(access.get('muted'))}

    def store_project_name(target: Any) -> str:
        root = project_of(target)
        return [part for part in root.replace('\\', '/').split('/') if part][-1] if root else ''

    def broadcast(target: Any, event: str, data: Any) -> None:
        """An event about a target, to everyone who may see it, each with the
        target as they may see it."""
        for person_id in store.audience_of(target):
            access = store.access_to(target, person_id)
            if access is None:
                continue
            if event == 'target':
                hub.publish(person_id, 'target', view_for(target, access))
            else:
                hub.publish(person_id, event, data)

    def target_view(target: Any) -> dict[str, Any]:
        return {
            'id': target['id'],
            'tool': target['tool'],
            'name': target['name'],
            'cwd': target['cwd'],
            'root': target['root'],
            'repoRoot': target['repo_root'],
            'project': target['project'],
            'machine': target['machine'],
            'connectedAt': target['connected_at'],
            'lastSeen': target['last_seen'],
            'endedAt': target['ended_at'],
        }

    def announce_response(person_id: int, response_id: str) -> None:
        response = store.response(response_id)
        target = None if response is None else store.target(response['target'])
        if response is not None and target is not None:
            broadcast(target, 'response', response)
            badges_later(store.to_notify(target))

    def badges_later(people: Any) -> None:
        """Brings these people's app badges up to date, off the request."""
        if push.apns is not None:
            badge_pool.submit(push.update_badges, list(people))

    # -- open to all ----------------------------------------------------------

    @app.get('/v1/health', response_model=Health)
    def health() -> dict[str, Any]:
        from .schema import formats

        return {'ok': True, 'api': API, 'version': VERSION, 'formats': formats()}

    # -- targets --------------------------------------------------------------

    @app.post('/v1/targets', response_model=Connected)
    def connect(body: ConnectIn, key: Annotated[Key, Depends(as_target)]) -> dict[str, Any]:
        if body.api != API:
            raise HTTPException(400, f'this server speaks api {API}, not {body.api}')
        target_id = store.connect_target(key, body.tool, body.session, body.name, body.cwd, body.root,
                                         body.repoRoot, body.machine, body.project)
        if body.service is not None:
            store.register_service(key.person_id, body.tool, body.service.name)
        target = owned_target(target_id, key)
        broadcast(target, 'target', None)
        owner = store.person(key.person_id)
        # All of them, each time: a session that didn't get this reply connects
        # again, so what it lists needs no word back.
        decided = store.decisions_of(key.person_id, target['machine'], project_of(target))
        store.decisions_seen(target, [row['id'] for row in decided])
        return {'api': API, 'target': target_id, 'person': owner['name'] if owner else None,
                'devicesAt': store.devices_at(key.person_id),
                'decisions': [decision_view(row) for row in decided]}

    @app.put('/v1/targets/{target_id}/items', response_model=QueueTaken)
    def send_queue(target_id: str, body: QueueIn, key: Annotated[Key, Depends(as_target)],
                   background: BackgroundTasks) -> dict[str, Any]:
        target = owned_target(target_id, key)
        before = {item['id']: item for item in store.items_of(target_id)}
        with deciding:
            store.replace_items(target_id, [item.model_dump() for item in body.items])
        items = store.items_of(target_id)
        store.forget_notices(target_id, [str(item['id']) for item in items])
        # A notification for what is new and open, or open and raised (to a
        # higher priority, or to blocking), sent after the reply, so a slow
        # push service never holds the session up. Each device then keeps
        # what reaches its threshold and it hasn't been told of.
        def raised(item: dict[str, Any]) -> bool:
            old = before.get(item['id'])
            return old is None or old['status'] != 'open' or level_of(item) > level_of(old)
        arrived = [item for item in items if item['status'] == 'open' and raised(item)]
        if arrived:
            # The owner, and whoever a share lets answer and hasn't muted it;
            # they see the project's name, not the owner's session.
            service = store.service_name(target['person_id'], target['tool'])
            for person_id in store.to_notify(target):
                where = target['name'] if person_id == target['person_id'] else store_project_name(target)
                background.add_task(push.notify, person_id, arrived, where or target['name'], target_id,
                                    'docket', service)
        # Items came, went or changed: badges follow, after any notification
        # (which carries its own badge).
        background.add_task(push.update_badges, store.to_notify(target))
        broadcast(target, 'queue', {'target': target_id, 'items': items_with_answers(target_id)})
        return {'items': [{'id': item['id'], 'revision': item['revision']} for item in items]}

    @app.get('/v1/targets/{target_id}/responses', response_model=Responses)
    async def wait_for_responses(
        target_id: str,
        key: Annotated[Key, Depends(as_target)],
        wait: Annotated[float, Query(ge=0, le=MAX_WAIT)] = 60.0,
    ) -> dict[str, Any]:
        target = owned_target(target_id, key)
        store.touch_target(target_id)
        with hub.listening(target_id) as woken:
            waiting = store.take_for_delivery(target_id, REDELIVER_AFTER)
            decided = store.take_decisions(target, REDELIVER_AFTER)
            if not waiting and not decided and wait > 0:
                await woken(wait)
                if not store.key_works(key.id):
                    # Revoked while it waited: what came since is not for it.
                    raise HTTPException(401, 'unknown, revoked or expired key')
                waiting = store.take_for_delivery(target_id, REDELIVER_AFTER)
                decided = store.take_decisions(target, REDELIVER_AFTER)
        for response in waiting:
            announce_response(key.person_id, response['id'])
        return {'responses': waiting, 'devicesAt': store.devices_at(key.person_id),
                'decisions': [decision_view(row) for row in decided]}

    @app.post('/v1/targets/{target_id}/responses/{response_id}/outcome', response_model=OutcomeTaken)
    def report_outcome(target_id: str, response_id: str, body: OutcomeIn,
                       key: Annotated[Key, Depends(as_target)]) -> dict[str, Any]:
        owned_target(target_id, key)
        response = store.response(response_id)
        if response is None or response['target'] != target_id:
            raise HTTPException(404, 'no such response')
        if response['state'] not in ('pending', 'delivered'):
            # Reported twice, as after a redelivery: the first report stands.
            return {'state': response['state']}
        # Settled only if still open, in one step: the person may be
        # withdrawing a held answer at this moment, and only one may win.
        if body.waiting is not None:
            if body.accepted:
                raise HTTPException(422, 'an answer is either accepted or waiting, not both')
            store.hold(response_id, body.waiting, body.reason, key)
        elif body.accepted:
            store.settle(response_id, 'accepted', outcome=body.outcome, key=key, only_from=OPEN)
        else:
            store.settle(response_id, 'review', conflict='rejected',
                         reason=body.reason or 'The session did not apply it.', key=key, only_from=OPEN)
        announce_response(key.person_id, response_id)
        return {'state': store.response(response_id)['state']}  # type: ignore[index]

    @app.post('/v1/targets/{target_id}/decisions/seen', response_model=DecisionsSeen)
    def decisions_seen(target_id: str, body: DecisionsSeenIn, key: Annotated[Key, Depends(as_target)]) -> dict[str, Any]:
        """A session has these decisions: don't offer them to it again."""
        return {'seen': store.decisions_seen(owned_target(target_id, key), body.ids)}

    @app.post('/v1/targets/{target_id}/end', response_model=Ended)
    def end(target_id: str, key: Annotated[Key, Depends(as_target)]) -> dict[str, Any]:
        target = owned_target(target_id, key)
        store.end_target(target_id, key)
        badges_later(store.to_notify(target))
        broadcast(store.target(target_id) or target, 'target', None)
        return {'ended': True}

    # -- clients --------------------------------------------------------------

    @app.get('/v1/targets', response_model=Targets)
    def list_targets(key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        return {'targets': [{**view_for(target, access), 'items': items_with_answers(target['id'])}
                            for target, access in store.visible_targets(key.person_id)]}

    @app.get('/v1/events')
    async def events(
        request: Request,
        key: Annotated[Key, Depends(seeing)],
        maxSeconds: Annotated[float | None, Query(gt=0)] = None,
    ) -> StreamingResponse:
        queue = hub.subscribe(key.person_id)

        async def stream() -> AsyncIterator[str]:
            began = time.monotonic()
            try:
                yield f'event: hello\ndata: {Hello(api=API).model_dump_json()}\n\n'
                while True:
                    left = None if maxSeconds is None else maxSeconds - (time.monotonic() - began)
                    if left is not None and left <= 0:
                        return
                    try:
                        message = await asyncio.wait_for(queue.get(), timeout=min(HEARTBEAT, left or HEARTBEAT))
                    except TimeoutError:
                        if await request.is_disconnected():
                            return
                        message = ': still here\n\n'
                    if message is None:
                        return  # Too far behind: the client connects again.
                    # The key was checked when the stream opened. Checked again
                    # before anything more goes out, so revoking it (here or by
                    # command) or its expiry ends the stream too.
                    if not store.key_works(key.id):
                        return
                    yield message
            finally:
                hub.unsubscribe(key.person_id, queue)

        return StreamingResponse(stream(), media_type='text/event-stream',
                                 headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})

    @app.put('/v1/targets/{target_id}/mute', response_model=Muted)
    def mute(target_id: str, body: MuteIn, key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        """Mutes or unmutes notifications from a project shared with this
        person: every session of that project, now and later. Its items still
        show; only the notifications stop."""
        target, access = visible_target(target_id, key)
        if access['role'] == 'owner':
            raise HTTPException(400, 'this is your own project: choose what notifies each device in its settings')
        store.set_muted(key.person_id, target, body.muted)
        badges_later([key.person_id])
        # Every session of the project shows the change, in each open client.
        for other in store.targets_of(target['person_id']):
            now = store.access_to(other, key.person_id)
            if now is not None and other['machine'] == target['machine'] and same_project(project_of(other), project_of(target)):
                hub.publish(key.person_id, 'target', view_for(other, now))
        return {'muted': body.muted}

    @app.post('/v1/targets/{target_id}/items/{item_id}/responses', response_model=ResponseOut)
    def respond(target_id: str, item_id: str, body: RespondIn,
                key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        target, access = visible_target(target_id, key)
        if not access['answer']:
            raise HTTPException(403, 'this project was shared with you to see, not to answer')
        if body.action == 'keep':
            item = store.item(target_id, item_id)
            if item is not None and item['status'] != 'assumed':
                raise HTTPException(400, 'only an item Claude moved on from can be cleared: answer this one instead')
        if body.action == 'answer' and not body.choices and body.text.strip() == '':
            raise HTTPException(400, 'an answer needs a choice or some words')
        # The owner's own setting decides how a moved-on item is handled.
        person = store.person(target['person_id'])
        signed = signature = signer = signer_key = None
        if body.signature is not None:
            # Checked here so a client's mistake shows at once; the session
            # checks again against the keys its person approved.
            registered = store.signing_key(key.id)
            if registered is None or registered['fingerprint'] != body.signature.key:
                raise HTTPException(400, 'this device has no signing key with that fingerprint: register it first')
            if body.nonce is None:
                raise HTTPException(400, 'a signed response needs a nonce')
            signed = signed_text(target_id, item_id, body.model_dump())
            if not verifies(registered['public_key'], signed, body.signature.value):
                raise HTTPException(400, 'the signature does not match the response')
            signature, signer, signer_key = body.signature.value, body.signature.key, registered['public_key']
        with deciding:
            state, conflict, reason = check(store, target_id, item_id, body, person['moved_on'] if person else 'review')
            if state == 'pending' and access['role'] == 'shared' and not access['through']:
                # Someone else's answer is a prompt to the owner's Claude: it waits
                # for the owner's OK unless the share lets it through.
                answerer = store.person(key.person_id)
                state, conflict = 'review', 'shared'
                reason = f"{answerer['name'] if answerer else 'Someone'} answered: waiting for {access['owner']}'s OK."
            response_id = store.add_response(
                target_id=target_id, item_id=item_id, item_revision=body.itemRevision, key=key, client=body.client,
                action=body.action,
                body=body.model_dump(exclude={'action', 'itemRevision', 'client', 'asCorrection', 'sentAt', 'nonce',
                                              'signature'}),
                signed=signed, signature=signature, signer=signer, signer_key=signer_key,
                as_correction=body.asCorrection, sent_at=body.sentAt, state=state, conflict=conflict, reason=reason,
            )
        if state == 'pending':
            hub.wake_target(target_id)
        announce_response(key.person_id, response_id)
        return store.response(response_id) or {}

    @app.get('/v1/review', response_model=Responses)
    def review(key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        return {'responses': store.to_review(key.person_id)}

    @app.post('/v1/responses/{response_id}/resolve', response_model=ResponseOut)
    def resolve(response_id: str, body: ResolveIn, key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        response = store.response(response_id)
        target = None if response is None else store.target(response['target'])
        access = None if target is None else store.access_to(target, key.person_id)
        mine = response is not None and store.response_sender(response_id) == key.person_id
        if response is None or target is None or (access is None and not mine):
            raise HTTPException(404, 'no such response')
        held = response['state'] == 'delivered' and response.get('waiting') is not None
        if response['state'] != 'review' and not (held and body.decision == 'dismiss'):
            raise HTTPException(409, f'this response is {response["state"]}, not held for review')
        # The owner settles anything held for their sessions. Whoever sent a
        # response may dismiss it; sending it on needs a share that lets their
        # answers through, and never skips the owner's OK on one held for it.
        if access is None or access['role'] != 'owner':
            if body.decision == 'send' and (response['conflict'] == 'shared' or not (access and access['through'])):
                raise HTTPException(403, 'only the owner can send this on')
            if body.decision == 'dismiss' and not mine:
                raise HTTPException(403, 'only the owner, or whoever sent it, can dismiss this')
        if body.decision == 'dismiss':
            # Held by the session, it may be applied at this moment: then the
            # session's word stands, and this says so.
            if not store.settle(response_id, 'dismissed', key=key, only_from=('delivered',) if held else ('review',)):
                current = store.response(response_id) or {}
                raise HTTPException(409, f'this response is {current.get("state")} now: too late to withdraw')
        else:
            with deciding:
                resend(response, key, body)
            hub.wake_target(response['target'])
        announce_response(key.person_id, response_id)
        return store.response(response_id) or {}

    def resend(response: dict[str, Any], key: Key, body: ResolveIn) -> None:
        """The person has looked and says send it. Each conflict was a reason to
        look, not a reason to refuse, except one: an answer already with the
        session can't be taken back."""
        target_id, item_id = response['target'], response['item']
        item = store.item(target_id, item_id)
        # What will go out: a follow-up when nothing is left to answer, against
        # the item as it is now, as a correction. A signature must cover that.
        action = 'followup' if item is None or response['conflict'] == 'rejected' else response['action']
        revision = response['itemRevision'] if item is None else item['revision']
        signed = signature = signer = signer_key = None
        if body.signature is not None:
            registered = store.signing_key(key.id)
            if registered is None or registered['fingerprint'] != body.signature.key:
                raise HTTPException(400, 'this device has no signing key with that fingerprint: register it first')
            if body.nonce is None:
                raise HTTPException(400, 'a signed resend needs a nonce')
            signed = signed_text(target_id, item_id, {
                **response['body'], 'action': action, 'itemRevision': revision, 'client': response['client'],
                'asCorrection': True, 'sentAt': body.sentAt, 'nonce': body.nonce})
            if not verifies(registered['public_key'], signed, body.signature.value):
                raise HTTPException(409, 'the signature does not match what would be sent (the item may have '
                                         'changed): look again')
            signature, signer, signer_key = body.signature.value, body.signature.key, registered['public_key']
        other = store.open_response_for(target_id, item_id)
        if other is not None and other['id'] != response['id']:
            if other['state'] == 'delivered':
                raise HTTPException(409, 'another answer to this item is already with the session')
            if not store.settle(other['id'], 'superseded', reason='The person chose another answer.', key=key,
                                only_from=('pending',)):
                raise HTTPException(409, 'another answer to this item is already with the session')
            announce_response(key.person_id, other['id'])
        if action == 'followup':
            # Nothing left to answer: it goes as a message, for Claude to weigh.
            store.set_action(response['id'], 'followup')
        store.set_signature(response['id'], signed, signature, signer, signer_key)
        store.reopen(response['id'], as_correction=True,
                     item_revision=None if item is None else item['revision'], key=key)

    @app.put('/v1/settings', response_model=Settings)
    def settings(body: SettingsIn, key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        store.set_moved_on(key.person_id, body.movedOn)
        return {'movedOn': body.movedOn}

    # -- signing in -------------------------------------------------------------

    @app.post('/v1/signin', response_model=SignedIn)
    def sign_in(body: SignInIn, request: Request, response: Response) -> dict[str, Any]:
        knock(request)
        if not same_origin(request):
            raise HTTPException(403, 'sign in from this server\'s own page')
        name, address = f'name:{body.name.casefold()}', f'address:{caller_address(request)}'
        cutoff = time.monotonic() - SIGN_IN_WINDOW
        for who in [who for who, ats in list(failures.items()) if not ats or ats[-1] <= cutoff]:
            failures.pop(who, None)  # Names and addresses tried long ago aren't kept.
        for who, most in ((name, SIGN_IN_FAILURES_PER_NAME), (address, SIGN_IN_FAILURES)):
            recent = [at for at in failures.get(who, ()) if at > cutoff]
            if len(recent) >= most and not (who == name and (name, address) in signed_in_from):
                raise HTTPException(429, 'too many failed sign-ins: wait a while and try again')
        person = store.person_for_password(body.name, body.password)
        if person is None:
            for who in (name, address):
                failures[who].append(time.monotonic())
            raise HTTPException(401, 'that name and password do not match')
        signed_in_from.add((name, address))
        return open_browser(person, request, response, 'browser')

    @app.get('/v1/signin/methods', response_model=SignInMethods)
    def sign_in_methods() -> dict[str, Any]:
        return {'password': True, 'access': access is not None, 'oidc': None if oidc is None else oidc.name}

    @app.get('/v1/signin/oidc', include_in_schema=False)
    def sign_in_with_oidc(request: Request) -> RedirectResponse:
        """Sends the browser to the provider to sign in."""
        knock(request)
        if oidc is None:
            raise HTTPException(404, 'this server does not sign in through an identity provider')
        try:
            where = oidc.start(f'{public_base(request)}/v1/signin/oidc/callback')
        except OidcUnavailable:
            return RedirectResponse('/docket?signin=provider-unavailable', status_code=303)
        return RedirectResponse(where, status_code=302)

    @app.get('/v1/signin/oidc/callback', include_in_schema=False)
    def oidc_callback(request: Request, state: str = '', code: str = '') -> RedirectResponse:
        """Where the provider sends the browser back. Whatever happens, it
        lands on the docket page, with a word on what went wrong, if anything:
        never anywhere the request names."""
        knock(request)
        if oidc is None:
            raise HTTPException(404, 'this server does not sign in through an identity provider')
        try:
            email = oidc.finish(state, code)
        except OidcUnavailable:
            return RedirectResponse('/docket?signin=provider-unavailable', status_code=303)
        if email is None:
            return RedirectResponse('/docket?signin=failed', status_code=303)
        person = store.person_by_email(email)
        if person is None:
            return RedirectResponse('/docket?signin=unknown-email', status_code=303)
        landing = RedirectResponse('/docket', status_code=303)
        open_browser(person, request, landing, f'browser ({oidc.name})')
        return landing

    @app.post('/v1/signin/access', response_model=SignedIn)
    def sign_in_with_access(request: Request, response: Response) -> dict[str, Any]:
        """Signs the browser in as whoever Cloudflare Access already signed
        in, once their token is checked."""
        knock(request)
        if access is None:
            raise HTTPException(404, 'this server does not use Cloudflare Access')
        if not same_origin(request):
            raise HTTPException(403, 'sign in from this server\'s own page')
        token = request.headers.get(ACCESS_HEADER)
        if not token:
            raise HTTPException(401, 'no Cloudflare Access token came with this request')
        try:
            email = access.email_of(token)
        except AccessUnavailable:
            raise HTTPException(503, 'Cloudflare Access\'s keys could not be read just now: try again shortly') from None
        if email is None:
            raise HTTPException(401, 'the Cloudflare Access token did not check out')
        person = store.person_by_email(email)
        if person is None:
            raise HTTPException(403, f'Cloudflare Access signed you in as {email}, but nobody here has that email. '
                                     f'The server\'s admin can add it: eponine person email NAME {email}')
        return open_browser(person, request, response, 'browser (Cloudflare Access)')

    def open_browser(person: Any, request: Request, response: Response, kind: str) -> dict[str, Any]:
        """Gives a signed-in browser a key of its own, in a cookie."""
        secret = 'dkc_' + secrets.token_urlsafe(32)
        expires_at = store.now() + BROWSER_DAYS * 86400
        label = browser_name(request.headers.get('user-agent') or '', request.headers.get('sec-ch-ua') or '')
        key_id = store.add_key(person['id'], label, 'client', {'see', 'answer'}, secret, expires_at=expires_at)
        store.audit('signin', person_id=person['id'], key_id=key_id, detail={'how': kind})
        response.set_cookie(COOKIE, secret, max_age=BROWSER_DAYS * 86400, httponly=True, samesite='strict',
                            secure=not is_local(request), path='/')
        return {'person': person['name'], 'expiresAt': expires_at}

    @app.post('/v1/signout', response_model=Ended)
    def sign_out(request: Request, response: Response,
                 docket_key: Annotated[str | None, Cookie()] = None) -> dict[str, Any]:
        if docket_key and not same_origin(request):
            raise HTTPException(403, 'sign out from this server\'s own page')
        if docket_key:
            store.revoke_key_secret(docket_key)
        response.delete_cookie(COOKIE, path='/', httponly=True, samesite='strict', secure=not is_local(request))
        return {'ended': True}

    @app.get('/v1/me', response_model=Me)
    def me(key: Annotated[Key, Depends(caller)]) -> dict[str, Any]:
        person = store.person(key.person_id)
        return {'person': person['name'] if person else '', 'label': key.label, 'kind': key.kind,
                'scopes': sorted(key.scopes), 'expiresAt': key.expires_at}

    # -- the person's keys --------------------------------------------------------

    @app.get('/v1/keys', response_model=Keys)
    def list_keys(key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        return {'keys': [key_view(row, key) for row in store.keys_of(key.person_id)]}

    @app.post('/v1/keys', response_model=KeyIssued)
    def issue_key(body: KeyNewIn, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        scopes = set(body.scopes)
        if body.kind == 'session' and scopes:
            raise HTTPException(400, 'a session key has no scopes: it publishes its own sessions and takes their answers')
        if body.kind == 'client' and 'see' not in scopes:
            raise HTTPException(400, 'a client key needs see, or see and answer')
        secret = ('dks_' if body.kind == 'session' else 'dkc_') + secrets.token_urlsafe(32)
        expires_at = None if body.expiresInDays is None else store.now() + body.expiresInDays * 86400
        key_id = store.add_key(key.person_id, body.label, body.kind, scopes, secret, expires_at=expires_at)
        store.audit('key.issue', person_id=key.person_id, key_id=key.id, detail={'issued': key_id})
        return {'key': secret, 'issued': key_view(store.key_row(key_id), key)}

    @app.post('/v1/keys/{key_id}/revoke', response_model=KeyRevoked)
    def revoke(key_id: int, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        row = store.key_row(key_id)
        # Someone else's key answers as missing: a key learns nothing of others'.
        if row is None or row['person_id'] != key.person_id:
            raise HTTPException(404, 'no such key')
        if row['revoked_at'] is not None:
            return {'revoked': True}
        store.revoke_key(key_id)
        if store.signing_key(key_id) is not None:
            devices_changed(key.person_id)
        return {'revoked': True}

    # -- teams -------------------------------------------------------------------------
    #
    # A team admin manages the team's members and default retention. Nothing
    # here shows anyone's sessions: those stay their owner's, until shared.

    def team_view(team: Any, person_id: int) -> dict[str, Any]:
        mine = store.membership(team['id'], person_id)
        return {'id': team['id'], 'name': team['name'], 'retentionDays': team['retention_days'],
                'admin': bool(mine and mine['is_admin']),
                'members': [{'name': row['name'], 'admin': bool(row['is_admin'])} for row in store.members_of(team['id'])]}

    def my_team(team_id: int, key: Key, admin: bool) -> Any:
        team = store.team(team_id)
        mine = None if team is None else store.membership(team_id, key.person_id)
        # A team one isn't in answers as missing, as others' targets do.
        if team is None or mine is None:
            raise HTTPException(404, 'no such team')
        if admin and not mine['is_admin']:
            raise HTTPException(403, 'only a team admin can do this')
        return team

    @app.get('/v1/teams', response_model=Teams)
    def list_teams(key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        return {'teams': [team_view(team, key.person_id) for team in store.teams_of(key.person_id)]}

    @app.put('/v1/teams/{team_id}/members', response_model=Team)
    def set_team_member(team_id: int, body: TeamMemberIn, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        team = my_team(team_id, key, admin=True)
        person = store.person_by_name(body.person)
        if person is None:
            raise HTTPException(404, f'no person named {body.person} on this server')
        current = store.membership(team_id, person['id'])
        if current is not None and current['is_admin'] and not body.admin and store.admins_of(team_id) == 1:
            raise HTTPException(409, 'a team keeps at least one admin: make another admin first')
        store.set_member(team_id, person['id'], body.admin, by=key.person_id)
        return team_view(team, key.person_id)

    @app.post('/v1/teams/{team_id}/members/remove', response_model=Team)
    def remove_team_member(team_id: int, body: TeamRemoveIn, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        person = store.person_by_name(body.person)
        leaving = person is not None and person['id'] == key.person_id
        # Anyone may leave a team; only an admin removes someone else.
        team = my_team(team_id, key, admin=not leaving)
        current = None if person is None else store.membership(team_id, person['id'])
        if person is None or current is None:
            raise HTTPException(404, f'{body.person} is not in this team')
        if current['is_admin'] and store.admins_of(team_id) == 1:
            raise HTTPException(409, 'a team keeps at least one admin: make another admin first')
        store.remove_member(team_id, person['id'], by=key.person_id)
        return team_view(team, key.person_id) if not leaving else {
            'id': team['id'], 'name': team['name'], 'retentionDays': team['retention_days'], 'admin': False,
            'members': []}

    @app.put('/v1/teams/{team_id}/retention', response_model=Team)
    def set_team_retention(team_id: int, body: TeamRetentionIn, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        my_team(team_id, key, admin=True)
        store.set_team_retention(team_id, body.days, by=key.person_id)
        return team_view(store.team(team_id), key.person_id)

    # -- sharing ---------------------------------------------------------------------

    def share_view(row: Any, given: bool) -> dict[str, Any]:
        name = [part for part in row['root'].replace('\\', '/').split('/') if part][-1]
        owner = store.person(row['owner_id'])
        return {'id': row['id'], 'owner': owner['name'] if owner else '', 'project': name,
                'root': row['root'] if given else None, 'machine': row['machine'] if given else None,
                'person': row['person_name'] if given else None, 'team': row['team_name'] if given else None,
                'canAnswer': bool(row['can_answer']), 'straightThrough': bool(row['straight_through']),
                'createdAt': row['created_at'], 'stakeholder': bool(row['stakeholder'])}

    def received_view(row: Any, person_id: int) -> dict[str, Any]:
        view = share_view(row, given=False)
        if row['person_id'] == person_id:
            view['person'] = store.person(person_id)['name']  # type: ignore[index]
        elif row['team_id'] is not None:
            team = store.team(row['team_id'])
            view['team'] = team['name'] if team else None
        return view

    @app.get('/v1/shares', response_model=Shares)
    def list_shares(key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        return {'given': [share_view(row, True) for row in store.shares_given(key.person_id)],
                'received': [received_view(row, key.person_id)
                             for row in store.shares_reaching(key.person_id, stakeholder=None)
                             if row['owner_id'] != key.person_id]}

    @app.post('/v1/shares', response_model=Share)
    def add_share(body: ShareIn, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        if (body.person is None) == (body.team is None):
            raise HTTPException(400, 'share with one person or one team')
        if body.straightThrough and not body.canAnswer:
            raise HTTPException(400, 'answers can go straight through only when answering is shared')
        if body.stakeholder and body.canAnswer:
            raise HTTPException(400, 'a stakeholder share is for stakeholder questions only: it answers nothing else')
        mine = [t for t in store.targets_of(key.person_id)
                if t['machine'] == body.machine and same_project(project_of(t), body.root)]
        if not mine:
            raise HTTPException(404, 'no project of yours with that root on that machine')
        person_id = team_id = None
        if body.person is not None:
            person = store.person_by_name(body.person)
            if person is None:
                raise HTTPException(404, f'no person named {body.person} on this server')
            if person['id'] == key.person_id:
                raise HTTPException(400, 'it is already yours')
            person_id = person['id']
        else:
            if store.team(body.team) is None or store.membership(body.team, key.person_id) is None:  # type: ignore[arg-type]
                raise HTTPException(404, 'no such team of yours')
            team_id = body.team
        share_id = store.add_share(key.person_id, body.machine, project_of(mine[0]), person_id=person_id,
                                   team_id=team_id, can_answer=body.canAnswer, straight_through=body.straightThrough,
                                   stakeholder=body.stakeholder)
        for target in mine:
            broadcast(target, 'target', None)
        if body.canAnswer:
            devices_changed(key.person_id)
        row = next(one for one in store.shares_given(key.person_id) if one['id'] == share_id)
        badges_later(store.people_of_share(row))
        return share_view(row, True)

    @app.post('/v1/shares/{share_id}/remove', response_model=KeyRevoked)
    def remove_share(share_id: int, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        row = store.share(share_id)
        # The owner removes any share of theirs; a person may leave one made to them.
        if row is None or (row['owner_id'] != key.person_id and row['person_id'] != key.person_id):
            raise HTTPException(404, 'no such share')
        reached = store.people_of_share(row)
        store.remove_share(share_id, by=key.person_id)
        badges_later(reached)
        return {'revoked': True}

    # -- stakeholder questions: what to build, for the people who decide it ---------
    #
    # A session proposes; its owner sends (or the project's standing approval
    # does); stakeholders answer on the page; every answer comes back to the
    # owner, who decides; the decision goes to the project's sessions. Nothing a
    # stakeholder writes reaches a session unless the owner decides on it.

    def project_name_of(root: str) -> str:
        return [part for part in root.replace('\\', '/').split('/') if part][-1] if root else ''

    def names_of(ids: list[int]) -> list[str]:
        people = [store.person(one) for one in ids]
        return [person['name'] for person in people if person]

    def question_view(row: Any, person_id: int) -> dict[str, Any]:
        mine = row['owner_id'] == person_id
        owner = store.person(row['owner_id'])
        answers = [{'id': one['id'], 'person': one['person_name'], 'choice': one['choice'], 'text': one['text'],
                    'answeredAt': one['answered_at']}
                   for one in store.stakeholder_answers(row['id']) if mine or one['person_id'] == person_id]
        addressees = json.loads(row['addressees'])
        return {'id': row['id'], 'project': project_name_of(row['root']), 'owner': owner['name'] if owner else '',
                'machine': row['machine'] if mine else None, 'root': row['root'] if mine else None,
                'title': row['title'], 'context': row['context'], 'options': json.loads(row['options']),
                'recommend': row['recommend'], 'to': names_of(addressees) if mine else [],
                'state': row['state'], 'createdAt': row['created_at'], 'sentAt': row['sent_at'],
                'decidedAt': row['decided_at'], 'decision': row['decision'], 'answers': answers, 'mine': mine}

    def decision_view(row: Any) -> dict[str, Any]:
        answered_by = None
        if row['decided_from'] is not None:
            given = next((one for one in store.stakeholder_answers(row['id']) if one['id'] == row['decided_from']), None)
            answered_by = given['person_name'] if given else None
        return {'id': row['id'], 'title': row['title'], 'context': row['context'],
                'options': json.loads(row['options']), 'decision': row['decision'] or '',
                'answeredBy': answered_by, 'decidedAt': row['decided_at']}

    def stakeholder_changed(row: Any) -> None:
        """Tells the owner's and the addressees' open clients to read it again."""
        for person_id in {row['owner_id'], *json.loads(row['addressees'])}:
            hub.publish(person_id, 'stakeholder', {'id': row['id']})

    def resolve_addressees(owner_id: int, machine: str, root: str, names: list[str]) -> list[int]:
        """The stakeholders a question is for, by name; none named means all."""
        stakeholders = store.stakeholders_of(owner_id, machine, root)
        if not names:
            return stakeholders
        chosen = []
        for name in names:
            person = store.person_by_name(name)
            if person is None or person['id'] not in stakeholders:
                known = ', '.join(names_of(stakeholders)) or 'none yet'
                raise HTTPException(400, f'{name} is not a stakeholder of this project (its stakeholders: {known})')
            chosen.append(person['id'])
        return sorted(set(chosen))

    def tell(background: BackgroundTasks, person_id: int, row: Any, title: str, purpose: str) -> None:
        """A notification to a person's devices about a stakeholder question,
        titled by what it is about (push.PURPOSES)."""
        item = {'id': f's{row["id"]}', 'title': title, 'meta': {}}
        background.add_task(push.notify, person_id, [item], project_name_of(row['root']), None, purpose)

    def owned_question(question_id: int, key: Key) -> Any:
        row = store.stakeholder_question(question_id)
        if row is None or row['owner_id'] != key.person_id:
            raise HTTPException(404, 'no such stakeholder question of yours')
        return row

    def send_out(row: Any, background: BackgroundTasks, request: Request) -> None:
        """A question goes out: its stakeholders' devices are notified, and the
        project's Discord channel, if it has one, is told: link only."""
        addressees = json.loads(row['addressees'])
        for person_id in addressees:
            tell(background, person_id, row, row['title'], 'stakeholder-question')
        webhook = store.discord_webhook(row['owner_id'], row['machine'], row['root'])
        if webhook:
            people = [store.person(one) for one in addressees]
            mentions = [person['discord_id'] for person in people if person and person['discord_id']]
            owner = store.person(row['owner_id'])
            link = f"{public_base(request)}/docket#s{row['id']}"
            background.add_task(notices.send, webhook, project_name_of(row['root']),
                                owner['name'] if owner else '', mentions, link)

    @app.post('/v1/targets/{target_id}/stakeholder-questions', response_model=StakeholderQuestion)
    def propose_stakeholder_question(target_id: str, body: StakeholderQuestionIn,
                                     key: Annotated[Key, Depends(as_target)],
                                     background: BackgroundTasks, request: Request) -> dict[str, Any]:
        """A session's question for its project's stakeholders. It waits for
        the owner to send it, unless the project has standing approval; with no
        stakeholders yet, it waits as a draft either way."""
        target = owned_target(target_id, key)
        root = project_of(target)
        addressees = resolve_addressees(key.person_id, target['machine'], root, body.to)
        goes = bool(addressees) and not store.approves_each(key.person_id, target['machine'], root)
        question_id = store.add_stakeholder_question(
            key.person_id, target['machine'], root, target_id, title=body.title, context=body.context,
            options=body.options, recommend=body.recommend, addressees=[] if not body.to else addressees,
            state='out' if goes else 'draft')
        row = store.stakeholder_question(question_id)
        if goes:
            store.edit_stakeholder_question(question_id, addressees=addressees)
            row = store.stakeholder_question(question_id)
            send_out(row, background, request)
        else:
            tell(background, key.person_id, row, body.title, 'stakeholder-draft')
        stakeholder_changed(row)
        return question_view(row, key.person_id)

    @app.get('/v1/stakeholder-questions', response_model=StakeholderQuestions)
    def list_stakeholder_questions(key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        return {'questions': [question_view(row, key.person_id) for row in store.stakeholder_questions_for(key.person_id)]}

    @app.post('/v1/stakeholder-questions/{question_id}/send', response_model=StakeholderQuestion)
    def send_stakeholder_question(question_id: int, body: StakeholderEditIn, key: Annotated[Key, Depends(managing)],
                                  background: BackgroundTasks, request: Request) -> dict[str, Any]:
        """The owner sends a draft, with any edits."""
        row = owned_question(question_id, key)
        if row['state'] != 'draft':
            raise HTTPException(409, f'this question is {row["state"]}, not a draft')
        names = body.to if body.to is not None else names_of(json.loads(row['addressees']))
        addressees = resolve_addressees(key.person_id, row['machine'], row['root'], names)
        if not addressees:
            raise HTTPException(409, 'this project has no stakeholders yet: share it with someone as a stakeholder')
        edits = {name: value for name, value in (('title', body.title), ('context', body.context),
                                                  ('options', body.options), ('recommend', body.recommend))
                 if value is not None}
        store.edit_stakeholder_question(question_id, addressees=addressees, **edits)
        if not store.send_stakeholder_question(question_id, key.person_id):
            raise HTTPException(409, 'this question is no longer a draft')
        row = store.stakeholder_question(question_id)
        send_out(row, background, request)
        stakeholder_changed(row)
        return question_view(row, key.person_id)

    @app.post('/v1/stakeholder-questions/{question_id}/withdraw', response_model=StakeholderQuestion)
    def withdraw_stakeholder_question(question_id: int, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        row = owned_question(question_id, key)
        if not store.withdraw_stakeholder_question(question_id, key.person_id):
            raise HTTPException(409, f'this question is {row["state"]}: it can no longer be withdrawn')
        row = store.stakeholder_question(question_id)
        stakeholder_changed(row)
        return question_view(row, key.person_id)

    @app.post('/v1/stakeholder-questions/{question_id}/answer', response_model=StakeholderQuestion)
    def answer_stakeholder_question(question_id: int, body: StakeholderAnswerIn,
                                    key: Annotated[Key, Depends(answering)],
                                    background: BackgroundTasks) -> dict[str, Any]:
        """A stakeholder's answer. It goes to the owner, never to a session."""
        row = store.stakeholder_question(question_id)
        addressed = (row is not None and key.person_id in json.loads(row['addressees'])
                     and key.person_id in store.stakeholders_of(row['owner_id'], row['machine'], row['root']))
        if row is None or not addressed:
            raise HTTPException(404, 'no such stakeholder question for you')
        if row['state'] != 'out':
            raise HTTPException(409, f'this question is {row["state"]}: it takes no more answers')
        if body.choice is None and not body.text.strip():
            raise HTTPException(400, 'an answer needs one of the options or some words')
        if body.choice is not None and body.choice not in json.loads(row['options']):
            raise HTTPException(400, 'that is not one of the options')
        store.answer_stakeholder_question(question_id, key, body.choice, body.text.strip())
        person = store.person(key.person_id)
        tell(background, row['owner_id'], row, f'{person["name"] if person else "A stakeholder"} answered: {row["title"]}',
             'stakeholder-answer')
        stakeholder_changed(row)
        return question_view(row, key.person_id)

    @app.post('/v1/stakeholder-questions/{question_id}/decide', response_model=StakeholderQuestion)
    def decide_stakeholder_question(question_id: int, body: StakeholderDecideIn,
                                    key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        """The owner decides: a stakeholder's answer as given, or their own
        words. The decision goes to every open session of the project, and to
        each that connects later."""
        row = owned_question(question_id, key)
        if row['state'] != 'out':
            raise HTTPException(409, f'this question is {row["state"]}: only one that is out can be decided')
        decision = body.text.strip()
        if body.answer is not None:
            given = next((one for one in store.stakeholder_answers(question_id) if one['id'] == body.answer), None)
            if given is None:
                raise HTTPException(404, 'no such answer to this question')
            if not decision:
                decision = ': '.join(part for part in (given['choice'], given['text']) if part)
        if not decision:
            raise HTTPException(400, 'a decision needs an answer to accept or some words')
        if not store.decide_stakeholder_question(question_id, decision, body.answer, key.person_id):
            raise HTTPException(409, 'this question was decided or withdrawn meanwhile')
        row = owned_question(question_id, key)
        for target in store.targets_of(key.person_id):
            if (target['ended_at'] is None and target['machine'] == row['machine']
                    and same_project(project_of(target), row['root'])):
                hub.wake_target(target['id'])
        stakeholder_changed(row)
        return question_view(row, key.person_id)

    @app.get('/v1/targets/{target_id}/stakeholder-settings', response_model=StakeholderSettings)
    def get_stakeholder_settings(target_id: str, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        target, access = visible_target(target_id, key)
        if access['role'] != 'owner':
            raise HTTPException(403, "only the project's owner sets how its stakeholder questions go out")
        root = project_of(target)
        stakeholders = store.stakeholders_of(key.person_id, target['machine'], root)
        people = [store.person(one) for one in stakeholders]
        return {'approveEach': store.approves_each(key.person_id, target['machine'], root),
                'stakeholders': names_of(stakeholders),
                'discord': store.discord_webhook(key.person_id, target['machine'], root) is not None,
                'unmentioned': [person['name'] for person in people if person and not person['discord_id']]}

    @app.put('/v1/targets/{target_id}/stakeholder-settings', response_model=StakeholderSettings)
    def put_stakeholder_settings(target_id: str, body: StakeholderSettingsIn,
                                 key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        target, access = visible_target(target_id, key)
        if access['role'] != 'owner':
            raise HTTPException(403, "only the project's owner sets how its stakeholder questions go out")
        root = project_of(target)
        if body.discordWebhook is not None:
            webhook = body.discordWebhook.strip()
            if webhook and not is_webhook(webhook):
                raise HTTPException(400, "that is not a Discord channel webhook: in the channel's settings,"
                                         ' Integrations, Webhooks, copy its URL (https://discord.com/api/webhooks/...)')
            store.set_discord_webhook(key.person_id, target['machine'], root, webhook or None)
        if body.approveEach is not None:
            store.set_approves_each(key.person_id, target['machine'], root, body.approveEach)
        return get_stakeholder_settings(target_id, key)

    # -- a device's signing key -----------------------------------------------------

    @app.get('/v1/signing-key', response_model=SigningKey)
    def get_signing_key(key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        registered = store.signing_key(key.id)
        return {'fingerprint': None if registered is None else registered['fingerprint']}

    @app.put('/v1/signing-key', response_model=SigningKey)
    def put_signing_key(body: SigningKeyIn, key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        try:
            public_key_of(body.publicKey)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        fingerprint = fingerprint_of(body.publicKey)
        store.set_signing_key(key, body.publicKey, fingerprint)
        devices_changed(key.person_id)
        return {'fingerprint': fingerprint}

    @app.get('/v1/devices', response_model=Devices)
    def devices(key: Annotated[Key, Depends(as_target)]) -> dict[str, Any]:
        """The devices whose signed answers may reach this key's sessions, so a
        session can offer to trust one before any answer comes from it."""
        return {'devices': store.devices_for(key.person_id)}

    def devices_changed(person_id: int) -> None:
        """A person's device came or went: wake the sessions it may answer, so
        their next reply carries the new devicesAt."""
        for owner in store.owners_reached_by(person_id):
            for target in store.targets_of(owner):
                if target['ended_at'] is None:
                    hub.wake_target(target['id'])

    # -- notifications to a device -------------------------------------------------

    @app.get('/v1/push/key', response_model=PushKey)
    def push_key(key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        return {'publicKey': push.public_key()}

    @app.put('/v1/push/subscription', response_model=PushSubscribed)
    def push_subscribe(body: PushSubscribeIn, request: Request,
                       key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        if not is_push_service(body.endpoint):
            raise HTTPException(400, 'that is not the address of a browser push service')
        notify_at = store.subscribe(key, body.endpoint, body.keys.p256dh, body.keys.auth, body.showText,
                                    public_base(request), body.notifyAt)
        return {'subscribed': True, 'showText': body.showText, 'notifyAt': notify_at}

    @app.put('/v1/push/apns', response_model=PushSubscribed)
    def apns_register(body: ApnsDeviceIn, key: Annotated[Key, Depends(seeing)],
                      background: BackgroundTasks) -> dict[str, Any]:
        """A native app registering its device token with Apple's push service."""
        if push.apns is None:
            raise HTTPException(404, 'this server sends no native notifications: it has no Apple push key')
        notify_at = store.add_apns_device(key, body.deviceToken, body.environment, body.showText, body.notifyAt)
        badge = store.set_apns_badge(body.deviceToken, body.badge)
        background.add_task(push.update_badges, [key.person_id])
        return {'subscribed': True, 'showText': body.showText, 'notifyAt': notify_at, 'badge': badge}

    @app.post('/v1/push/apns/remove', response_model=PushSubscribed)
    def apns_remove(body: ApnsDeviceRemoveIn, key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        store.remove_apns_device(key.person_id, body.deviceToken)
        return {'subscribed': False, 'showText': False}

    @app.post('/v1/push/unsubscribe', response_model=PushSubscribed)
    def push_unsubscribe(body: PushUnsubscribeIn, key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        store.unsubscribe(key.person_id, body.endpoint)
        return {'subscribed': False, 'showText': False}

    # -- signing in a machine by device code --------------------------------------

    @app.post('/v1/device', response_model=DeviceStarted)
    def device_start(body: DeviceStartIn, request: Request) -> dict[str, Any]:
        knock(request)
        scopes = set(body.scopes)
        if body.kind == 'session' and scopes:
            raise HTTPException(400, 'a session key has no scopes: it publishes its own sessions and takes their answers')
        if body.kind == 'client' and 'see' not in scopes:
            raise HTTPException(400, 'a client key needs see, or see and answer')
        device_code, user_code = store.start_device(body.label, DEVICE_LIFETIME, body.kind, scopes)
        return {'deviceCode': device_code, 'userCode': user_code,
                'verificationUri': f'{public_base(request)}/docket/connect',
                'expiresIn': DEVICE_LIFETIME, 'interval': DEVICE_INTERVAL}

    @app.post('/v1/device/token', response_model=DeviceToken)
    def device_token(body: DeviceTokenIn, request: Request) -> dict[str, Any]:
        knock(request)
        status, secret = store.take_device_key(body.deviceCode)
        return {'status': status, 'key': secret}

    @app.get('/v1/device/{user_code}', response_model=DeviceRequest)
    def device_request(user_code: str, key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        row = store.device_by_user_code(user_code)
        if row is None:
            raise HTTPException(404, 'no such code waiting: it may have expired, or been used')
        return {'userCode': row['user_code'], 'label': row['label'], 'kind': row['kind'] or 'session',
                'scopes': sorted(scope for scope in (row['scopes'] or '').split(',') if scope),
                'expiresAt': row['expires_at']}

    @app.post('/v1/device/decide', response_model=DeviceDecided)
    def device_decide(body: DeviceDecideIn, key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        if store.decide_device(body.userCode, key.person_id, body.approve) is None:
            raise HTTPException(404, 'no such code waiting: it may have expired, or been used')
        return {'approved': body.approve}

    # -- the docket page --------------------------------------------------------

    @app.get('/', include_in_schema=False)
    def home() -> RedirectResponse:
        return RedirectResponse('/docket', status_code=307)

    # Two pages, one server: Docket, a client of this server like any other,
    # and Eponine's own, for a person's keys and teams and for letting a
    # machine in. The addresses are older than that line, so both keep /docket.

    @app.get('/docket', include_in_schema=False)
    def docket_page() -> Response:
        return page_file('docket/index.html')

    @app.get('/docket/connect', include_in_schema=False)
    @app.get('/docket/keys', include_in_schema=False)
    def account_page() -> Response:
        return page_file('account/index.html')

    @app.get('/docket/{name:path}', include_in_schema=False)
    def page_asset(name: str, v: str | None = None) -> Response:
        if name not in page_files() or name.endswith('.html'):
            raise HTTPException(404, 'no such file')
        return page_file(name, v)

    return app


class BodyCap:
    """Refuses a request larger than MAX_BODY: at once when it says so, else
    as soon as it has sent that much. It comes before anything reads the
    request, so before its key is checked: anyone can send one."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        length = dict(scope['headers']).get(b'content-length', b'')
        if length.isdigit() and int(length) > MAX_BODY:
            await JSONResponse({'detail': 'request too large'}, status_code=413)(scope, receive, send)
            return
        read = 0

        async def counted() -> Any:
            nonlocal read
            message = await receive()
            read += len(message.get('body', b''))
            if read > MAX_BODY:
                raise HTTPException(413, 'request too large')
            return message

        await self.app(scope, counted, send)


#: A browser's name, by a mark in its user-agent, first match wins: Edge and
#: Opera also say Chrome, Chrome also says Safari, and iPhone browsers all
#: say Safari.
BROWSERS = (('Edg', 'Edge'), ('OPR/', 'Opera'), ('FxiOS', 'Firefox'), ('Firefox/', 'Firefox'),
            ('CriOS', 'Chrome'), ('Chrome/', 'Chrome'), ('Safari/', 'Safari'),
            # Safari's own version: enough when an old label lost the end.
            ('Version/', 'Safari'))
SYSTEMS = (('iPhone', 'iPhone'), ('iPad', 'iPad'), ('Android', 'Android'), ('Windows', 'Windows'),
           ('CrOS', 'ChromeOS'), ('Macintosh', 'Mac'), ('Linux', 'Linux'))


def browser_name(agent: str, brands: str = '') -> str:
    """A browser's key, named the way a person would say it: "Safari on Mac".
    Short, so it fits where a device is named, such as a trust prompt.
    `brands` is the Sec-CH-UA header, where a Chromium browser names itself:
    Brave says Chrome in its user-agent, but Brave there."""
    browser = 'Brave' if '"Brave"' in brands else next((name for mark, name in BROWSERS if mark in agent), None)
    system = next((name for mark, name in SYSTEMS if mark in agent), None)
    if browser and system:
        return f'{browser} on {system}'
    return browser or (f'A browser on {system}' if system else 'A browser')


def address_of(request: Request, behind_proxy: bool = False, cloudflare: bool = False) -> str:
    """Who is calling, by address. Behind a tunnel or proxy every connection
    comes from it, so a header names the caller, and only one that the caller
    can't write is believed: Cloudflare's own when requests come through
    Cloudflare; else the last address in X-Forwarded-For, which the proxy
    itself added after whatever the caller sent. Either only from this machine,
    or when the server is told it is behind a proxy."""
    direct = request.client.host if request.client is not None else 'unknown'
    named = None
    if cloudflare and (behind_proxy or is_loopback_address(direct)):
        named = request.headers.get('cf-connecting-ip')
    if not named and behind_proxy:
        named = (request.headers.get('x-forwarded-for') or '').split(',')[-1].strip()
    return one_caller(named or direct)


def one_caller(address: str) -> str:
    """An address as the limits count it: a household or a machine is given a
    whole /64 of IPv6 addresses to use as it likes, so that is one caller."""
    try:
        found = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(found, ipaddress.IPv6Address):
        if found.ipv4_mapped is not None:
            return str(found.ipv4_mapped)
        return str(ipaddress.ip_network((found, 64), strict=False))
    return str(found)


def is_loopback_address(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == 'localhost'


def is_local(request: Request) -> bool:
    """Whether the browser reached this server on its own machine, where a
    cookie can't be marked secure over plain HTTP."""
    host = (request.headers.get('host') or '').rsplit(':', 1)[0].strip('[]')
    return is_loopback_address(host) and request.headers.get('x-forwarded-proto', 'http') != 'https'


def public_base(request: Request) -> str:
    """This server's address as the browser sees it: behind a tunnel or
    proxy, the scheme is the one it forwards."""
    scheme = request.headers.get('x-forwarded-proto') or request.url.scheme
    return f'{scheme}://{request.headers.get("host") or request.url.netloc}'


def same_origin(request: Request) -> bool:
    """Whether a browser request comes from a page this server served. A
    browser always says where a cross-site request comes from, so a request
    that names no origin at all came from a program, not another site."""
    origin = request.headers.get('origin')
    if origin is None:
        return request.headers.get('sec-fetch-site') in (None, 'same-origin', 'none')
    return urlsplit(origin).netloc == request.headers.get('host')


#: What a page's file is served as, by its ending. No other file is served.
PAGE_TYPES = {
    '.html': 'text/html; charset=utf-8',
    '.js': 'text/javascript; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.webmanifest': 'application/manifest+json; charset=utf-8',
    '.svg': 'image/svg+xml',
}

#: The page runs only its own script and talks only to this server. No inline
#: script or style, no frames, no forms posted elsewhere: item text that got
#: through as markup still could not run or leave.
PAGE_HEADERS = {
    'Content-Security-Policy': (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
        "manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'X-Frame-Options': 'DENY',
    'Cache-Control': 'no-cache',
}


@functools.cache
def page_files() -> dict[str, bytes]:
    """The pages' files as they are kept, each by its path under page/: the
    list of what may be served, so no path in a request reaches the disk."""
    found: dict[str, bytes] = {}

    def look(folder: Any, under: str) -> None:
        for entry in folder.iterdir():
            if entry.is_dir():
                look(entry, f'{under}{entry.name}/')
            elif PurePosixPath(entry.name).suffix in PAGE_TYPES:
                # The same bytes, so the same addresses, whatever line
                # endings a checkout gave it.
                found[under + entry.name] = entry.read_bytes().replace(b'\r\n', b'\n')

    look(resources.files(__package__).joinpath('page'), '')
    return found


def page_stamp(name: str) -> str:
    return hashlib.sha256(page_bytes(name)).hexdigest()[:12]


def page_imports(name: str) -> list[str]:
    """The scripts a script imports, by their paths under page/."""
    text = page_files()[name].decode('utf-8')
    return [posixpath.normpath(posixpath.join(posixpath.dirname(name), found))
            for found in re.findall(r"^import [^;]*?'(\.[^']+)';", text, re.MULTILINE)]


@functools.cache
def page_bytes(name: str) -> bytes:
    """A file as it is served. Every script and stylesheet is named with a
    fingerprint of its contents, and a script's contents name what it imports
    the same way: so a change anywhere gives new addresses all the way up, no
    cache can mix two versions, and each address can be kept for good."""
    text = page_files()[name].decode('utf-8')
    if name.endswith('.js'):
        def stamped(found: re.Match[str]) -> str:
            path = posixpath.normpath(posixpath.join(posixpath.dirname(name), found[2]))
            return f"{found[1]}{found[2]}?v={page_stamp(path)}';"

        text = re.sub(r"(^import [^;]*?')(\.[^']+)';", stamped, text, flags=re.MULTILINE)
    elif name.endswith('.html'):
        text = re.sub(r'<!-- include (\S+) -->\n', lambda found: page_files()[found[1]].decode('utf-8'), text)

        def ahead(found: re.Match[str]) -> str:
            # Every script the page will need, asked for at once: else each
            # is found only when the one importing it has arrived.
            needed: list[str] = []
            waiting = page_imports(found[1])
            while waiting:
                path = waiting.pop(0)
                if path not in needed:
                    needed.append(path)
                    waiting += page_imports(path)
            return ''.join(f'<link rel="modulepreload" href="/docket/{path}">\n' for path in needed) + found[0]

        text = re.sub(r'<script type="module" src="/docket/([^"]+)"></script>', ahead, text)
        text = re.sub(r'"/docket/([^"]+\.(?:js|css))"', lambda found: f'"/docket/{found[1]}?v={page_stamp(found[1])}"', text)
    return text.encode('utf-8')


def page_file(name: str, version: str | None = None) -> Response:
    headers = PAGE_HEADERS
    if version is not None and version == page_stamp(name):
        # This address will only ever mean these contents.
        headers = {**PAGE_HEADERS, 'Cache-Control': 'public, max-age=31536000, immutable'}
    return Response(page_bytes(name), media_type=PAGE_TYPES[PurePosixPath(name).suffix], headers=headers)


def check(store: Store, target_id: str, item_id: str, body: RespondIn, moved_on: str) -> tuple[str, str | None, str | None]:
    """Whether a new response can wait for its target, or must be held for the
    person to review first, and why."""
    item = store.item(target_id, item_id)
    if item is None:
        return 'review', 'gone', f'{item_id} is no longer in the queue.'
    other = store.open_response_for(target_id, item_id)
    if other is not None:
        return 'review', 'pending', f'Another response to {item_id}, from {other["client"]}, is already waiting.'
    if body.itemRevision != item['revision']:
        return 'review', 'changed', f'{item_id} changed after it was read.'
    # Keeping what Claude went with is the one response to a moved-on item
    # that is no correction, so it needs no second look.
    if item['status'] == 'assumed' and not body.asCorrection and moved_on == 'review' and body.action != 'keep':
        went = item.get('meta', {}).get('assumption')
        return 'review', 'moved_on', (
            f'Claude already moved on from {item_id}' + (f', going with: {went}' if went else '') + '.')
    return 'pending', None, None
