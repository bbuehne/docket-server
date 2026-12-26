"""What the calls share."""

import threading
import time
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import BackgroundTasks, Cookie, Depends, Header, HTTPException, Request

from ..access import AccessGate
from ..callers import address_of, same_origin
from ..discord import DiscordNotices
from ..hub import Hub
from ..oidc import OidcProvider
from ..push import Pusher
from ..store import Key, project_name, project_of, same_project, Store

if TYPE_CHECKING:
    from .files import Files

RATE_PER_MINUTE = 240
#: Calls allowed per address per minute to what needs no key: signing in,
#: and a machine starting or polling a device code.
OPEN_PER_MINUTE = 30


@dataclass
class Questions:
    """What the calls about stakeholder questions share with those about the
    files sent in under one."""

    view: Callable[[Any, int], dict[str, Any]]
    changed: Callable[[Any], None]
    tell: Callable[[BackgroundTasks, int, Any, str, str], None]
    upload_view: Callable[[Any, float | None], dict[str, Any]]


class Server:
    """What every call shares: the data, who is waiting, and ways to notify;
    who may call what; and what a person may see of a target."""

    def __init__(self, store: Store, push: Pusher, notices: DiscordNotices, access: AccessGate | None,
                 oidc: OidcProvider | None, behind_proxy: bool, cloudflare: bool,
                 files: 'Files | None' = None) -> None:
        self.store = store
        self.push = push
        self.notices = notices
        self.access = access
        self.oidc = oidc
        #: The Havresac that holds items' files; None when there is none.
        self.files = files
        #: Set by the calls about stakeholder questions, for those about uploads.
        self.questions: Questions
        self.hub = Hub()
        self.behind_proxy = behind_proxy
        self.through_cloudflare = cloudflare or access is not None
        # Badge-only updates to native apps, one at a time, off the request:
        # Apple may be slow, and a session's call must never wait on it.
        self.badge_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='badges')
        # Held from looking at an item to acting on what was seen, so that two
        # answers, or an answer and a new queue, can't each miss the other.
        self.deciding = threading.RLock()
        self.announcing = threading.Lock()
        spent: dict[int, list[float]] = defaultdict(list)
        knocks: dict[str, list[float]] = defaultdict(list)

        # Who may call: each call names one of these as what it depends on.
        # They are made here, not methods, since FastAPI has them name each other.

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

        def streaming(key: Annotated[Key, Depends(caller)]) -> Key:
            if key.kind != 'client' or not key.scopes & {'see', 'lists:read'}:
                raise HTTPException(403, 'this needs a client key that can see, or that reads issue lists')
            return key

        def publishing_lists(key: Annotated[Key, Depends(caller)]) -> Key:
            if key.kind != 'client' or 'lists:publish' not in key.scopes:
                raise HTTPException(403, 'this needs a key that publishes issue lists')
            return key

        def reading_lists(key: Annotated[Key, Depends(caller)]) -> Key:
            if key.kind != 'client' or 'lists:read' not in key.scopes:
                raise HTTPException(403, 'this needs a key that reads issue lists')
            return key

        def answering(key: Annotated[Key, Depends(caller)]) -> Key:
            if key.kind != 'client' or 'answer' not in key.scopes:
                raise HTTPException(403, 'this key cannot answer')
            return key

        def managing(key: Annotated[Key, Depends(caller)]) -> Key:
            """Keys are managed only with a key that may see and answer: a
            signed-in browser, or a desktop app. One that only sees, such as a
            dashboard's, can't make or take away keys."""
            if key.kind != 'client' or not {'see', 'answer'} <= key.scopes:
                raise HTTPException(403, 'managing keys needs a key that can see and answer, such as a signed-in browser')
            return key

        def knock(request: Request) -> None:
            """A limit on calls that need no key, per address."""
            who = self.caller_address(request)
            recent = [at for at in knocks[who] if at > time.monotonic() - 60]
            if len(recent) >= OPEN_PER_MINUTE:
                raise HTTPException(429, 'too many requests: slow down')
            recent.append(time.monotonic())
            knocks[who] = recent

        self.caller = caller
        self.as_target = as_target
        self.seeing = seeing
        self.streaming = streaming
        self.publishing_lists = publishing_lists
        self.reading_lists = reading_lists
        self.answering = answering
        self.managing = managing
        self.knock = knock

    def caller_address(self, request: Request) -> str:
        return address_of(request, self.behind_proxy, self.through_cloudflare)

    def items_with_answers(self, target_id: str) -> list[dict[str, Any]]:
        return [{**item, 'response': self.store.unsettled_response_for(target_id, item['id'])}
                for item in self.store.items_of(target_id)]

    def decided_for(self, target: Any, access: dict[str, Any], person_id: int) -> list[dict[str, Any]]:
        """The decisions this person may see, and change: the owner all of
        them, whoever else may answer only their own."""
        if access['role'] != 'owner' and not access['answer']:
            return []
        return [{**one, 'response': self.store.unsettled_response_for(target['id'], one['id'])}
                for one in self.store.decided_of(target['id'], None if access['role'] == 'owner' else person_id)]

    def owned_target(self, target_id: str, key: Key) -> Any:
        target = self.store.target(target_id)
        # Someone else's target answers as missing, not as forbidden: a key
        # learns nothing about what other people have.
        if target is None or target['person_id'] != key.person_id:
            raise HTTPException(404, 'no such target')
        return target

    def visible_target(self, target_id: str, key: Key) -> tuple[Any, dict[str, Any]]:
        """A target this key's person may see, as owner or through a share,
        and what they may do with it. Anything else answers as missing."""
        target = self.store.target(target_id)
        access = None if target is None else self.store.access_to(target, key.person_id)
        if target is None or access is None:
            raise HTTPException(404, 'no such target')
        return target, access

    def view_for(self, target: Any, access: dict[str, Any]) -> dict[str, Any]:
        """A target as a person sees it. Someone it is shared with sees the
        project's name and its owner, never the owner's machine or folders."""
        view = self.target_view(target)
        if access['role'] == 'owner':
            return view
        name = (self.store_project_name(target) or target['name'])
        return {**view, 'cwd': name, 'root': name, 'repoRoot': None, 'project': name, 'machine': access['owner'],
                'owner': access['owner'], 'access': 'answer' if access['answer'] else 'see',
                'muted': bool(access.get('muted')),
                # Theirs to change is their own answer. Leaving a question
                # unanswered is the owner's to say.
                'actions': [one for one in view['actions'] if one == 'change' and access['answer']]}

    def store_project_name(self, target: Any) -> str:
        return self.project_name_of(project_of(target))

    def project_name_of(self, root: str) -> str:
        return project_name(root)

    def broadcast(self, target: Any, event: str, data: Any) -> None:
        """An event about a target, to everyone who may see it, each with the
        target as they may see it."""
        for person_id in self.store.audience_of(target):
            access = self.store.access_to(target, person_id)
            if access is None:
                continue
            if event == 'target':
                self.hub.publish(person_id, 'target', self.view_for(target, access))
            elif event == 'queue':
                self.hub.publish(person_id, event, {**data, 'decided': self.decided_for(target, access, person_id)})
            elif event == 'response' and data['action'] == 'change' and access['role'] != 'owner' \
                    and self.store.response_sender(data['id']) != person_id:
                continue  # A decision is shown only to the owner and whoever made it.
            else:
                self.hub.publish(person_id, event, data)

    def target_view(self, target: Any) -> dict[str, Any]:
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
            'actions': [one for one in target['actions'].split(',') if one],
            'origin': target['origin'],
        }

    def announce_response(self, person_id: int, response_id: str) -> None:
        # Read and told in one turn: two threads telling of the same response
        # must not tell of its earlier state last.
        with self.announcing:
            response = self.store.response(response_id)
            target = None if response is None else self.store.target(response['target'])
            if response is not None and target is not None:
                self.broadcast(target, 'response', response)
                # Whoever sent it hears what became of it, also when the
                # project is no longer shared with them.
                sender = self.store.response_sender(response_id)
                if sender is not None and sender not in self.store.audience_of(target):
                    self.hub.publish(sender, 'response', response)
        if response is not None and target is not None:
            self.badges_later(self.store.to_notify(target))

    def announce_queue(self, target_id: str) -> None:
        """A target's items changed. They carry their answers, so they are read
        and told in turn with those (see announce_response)."""
        with self.announcing:
            target = self.store.target(target_id)
            if target is not None:
                self.broadcast(target, 'queue', {'target': target_id, 'items': self.items_with_answers(target_id)})

    def badges_later(self, people: Any) -> None:
        """Brings these people's app badges up to date, off the request."""
        if self.push.apns is not None:
            self.badge_pool.submit(self.push.update_badges, list(people))

    def devices_changed(self, person_id: int) -> None:
        """A person's device came or went: wake the sessions it may answer, so
        their next reply carries the new devicesAt."""
        for owner in self.store.owners_reached_by(person_id):
            self.wake_sessions_of(owner)

    def wake_for(self, target: Any) -> None:
        """Something waits for a target: it is woken, or, if it has ended, its
        project's other sessions on that computer are, which may be offered it."""
        if target['ended_at'] is None:
            self.hub.wake_target(target['id'])
        else:
            self.wake_project(target['person_id'], target['machine'], project_of(target))

    def wake_project(self, owner_id: int, machine: str, root: str) -> None:
        for target in self.store.targets_of(owner_id):
            if target['ended_at'] is None and target['machine'] == machine and same_project(project_of(target), root):
                self.hub.wake_target(target['id'])

    def wake_sessions_of(self, person_id: int) -> None:
        for target in self.store.targets_of(person_id):
            if target['ended_at'] is None:
                self.hub.wake_target(target['id'])
