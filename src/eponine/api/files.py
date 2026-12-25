"""Files, which a companion service, Havresac, holds. Eponine keeps none: it
says whose key one is, lets a person open the files of an item they may see,
says which files waiting items still point to, and passes on what Havresac
has to tell people.

An item points to its files in its content:
`files: {bundle, digest, items: [{label, type, size, digest}]}`.

These calls are for Havresac and the page, and are described in
docs/havresac.md, not in the message schema.
"""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from typing import Annotated, Any

import httpx2
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import Field

from ..models import LINE_PATTERN, Strict
from ..push import Pusher
from ..store import Key, project_name, project_of, Store
from .server import Server

log = logging.getLogger(__name__)

#: How long a ticket opens anything: a long recording, listened to with breaks.
TICKET_FOR = 4 * 3600.0
#: Havresac hasn't cleaned up for this long: its owner is told.
CLEANING_LATE = 2 * 86400.0
WARN_AGAIN = 7 * 86400.0
WARNED = 'files_warned'
FIRST_ASKED = 'files_first_asked'

BundleId = Annotated[str, Field(pattern=r'^[a-z0-9]{26,64}$')]


class TicketIn(Strict):
    """Which item's files to open, or which stakeholder question's."""

    target: Annotated[str, Field(max_length=64)] = ''
    item: Annotated[str, Field(max_length=64)] = ''
    question: Annotated[int, Field(ge=1, le=2 ** 62)] | None = None
    #: One file that was sent in under the question, instead of the question's own.
    upload: Annotated[int, Field(ge=1, le=2 ** 62)] | None = None


class KeepPageIn(TicketIn):
    """Keeps the page that came with an item or a question as a template,
    under this name; or, if it was made as one, as the new version of it."""

    name: Annotated[str, Field(pattern=LINE_PATTERN, min_length=1, max_length=80)] | None = None
    about: Annotated[str, Field(pattern=LINE_PATTERN, max_length=500)] = ''


class CheckIn(Strict):
    ticket: Annotated[str, Field(max_length=2000)]


class Held(Strict):
    bundle: BundleId
    owner: Annotated[int, Field(ge=0, le=2 ** 62)]


class InUseIn(Strict):
    bundles: Annotated[list[Held], Field(max_length=500)]


def bundle_of(item: dict[str, Any]) -> str | None:
    files = (item.get('content') or {}).get('files')
    bundle = files.get('bundle') if isinstance(files, dict) else None
    return bundle if isinstance(bundle, str) else None


def question_shown(store: Store, question_id: int, person_id: int) -> Any:
    """A stakeholder question whose files this person may open: their own, or
    one sent to them that hasn't been withdrawn. Closing it doesn't end that."""
    row = store.stakeholder_question(question_id)
    if row is None or row['files'] is None:
        return None
    return row if row['owner_id'] == person_id or store.sent_to(row, person_id) else None


def upload_shown(store: Store, upload_id: int, person_id: int) -> Any:
    """A file sent in that this person may open, with its question: they own
    the question, or sent the file themself."""
    upload = store.upload(upload_id)
    row = None if upload is None or upload['removed_at'] is not None else store.stakeholder_question(upload['question_id'])
    if upload is None or row is None:
        return None
    is_theirs = upload['person_id'] == person_id and store.sent_to(row, person_id)
    return (upload, row) if row['owner_id'] == person_id or is_theirs else None


# -- tickets: signed here, and checked here -----------------------------------------


def _signature(store: Store, body: str) -> str:
    secret = store.setting('files_secret', lambda: secrets.token_hex(32))
    return hmac.new(bytes.fromhex(secret), body.encode('ascii'), hashlib.sha256).hexdigest()


def make_ticket(store: Store, kind: str, owner: int, key: Key | None = None, bundle: str = '',
                target: str = '', question: int | None = None, upload: int | None = None) -> dict[str, Any]:
    """Opens files for a while: `view` one bundle, `manage` all of a person's,
    `add` one file that a stakeholder sends in, `server` for Eponine's own calls. It names the key it was given to, so
    signing out ends it."""
    expires_at = store.now() + TICKET_FOR
    said = {'kind': kind, 'owner': owner, 'bundle': bundle, 'target': target, 'question': question, 'upload': upload,
            'expiresAt': expires_at,
            'key': None if key is None else key.id, 'person': None if key is None else key.person_id}
    body = base64.urlsafe_b64encode(json.dumps(said, separators=(',', ':')).encode('ascii')).decode('ascii').rstrip('=')
    return {'ticket': f'{body}.{_signature(store, body)}', 'expiresAt': expires_at}


def read_ticket(store: Store, ticket: str) -> dict[str, Any] | None:
    """What a ticket opens, if it is one of ours, in time, and whoever has it
    may still see what it is for."""
    body, _, signature = ticket.partition('.')
    if not ticket.isascii() or not hmac.compare_digest(signature, _signature(store, body)):
        return None
    said = json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))
    if said['expiresAt'] <= store.now():
        return None
    if said['key'] is not None and not store.key_works(said['key']):
        return None
    found = {name: said[name] for name in ('kind', 'owner', 'bundle', 'expiresAt')}
    upload_id = said.get('upload')
    if said['kind'] == 'add':
        file = incoming(store, upload_id, said['person'])
        return None if file is None else {**found, 'file': file}
    if said['kind'] == 'view' and upload_id is not None and said['target']:
        target, upload = store.target(said['target']), store.upload(upload_id)
        if target is None or upload is None or not store.is_passed_to(
                upload, said['person'], target['machine'], project_of(target)):
            return None
    elif said['kind'] == 'view' and upload_id is not None:
        if upload_shown(store, upload_id, said['person']) is None:
            return None
    elif said['kind'] == 'view' and said.get('question') is not None:
        if question_shown(store, said['question'], said['person']) is None:
            return None
    elif said['kind'] == 'view':
        target = store.target(said['target'])
        if target is None or store.access_to(target, said['person']) is None:
            return None
    return found


def incoming(store: Store, upload_id: int, person_id: int) -> dict[str, Any] | None:
    """The one file an `add` ticket lets in, while its sender still may."""
    upload = store.upload(upload_id)
    question = None if upload is None or upload['removed_at'] is not None else store.stakeholder_question(upload['question_id'])
    if upload is None or question is None or upload['person_id'] != person_id or not store.may_upload(question, person_id):
        return None
    # Its sender can read this too, so it names the project and not its folder.
    return {'sender': person_id, 'senderName': upload['person_name'], 'project': project_name(question['root']),
            'title': f"For: {question['title']}", 'name': upload['name'], 'type': upload['type'], 'size': upload['size'],
            'digest': upload['digest']}


# -- the calls ------------------------------------------------------------------------


def add(app: FastAPI, server: Server) -> None:
    store = server.store

    def address() -> str:
        if server.files is None:
            raise HTTPException(404, 'this server has no place for files')
        return server.files.address

    @app.get('/v1/files', include_in_schema=False)
    def files(key: Annotated[Key, Depends(server.caller)]) -> dict[str, Any]:
        """Where files go; null when this server has no place for them."""
        return {'address': None if server.files is None else server.files.address}

    @app.get('/v1/files/whoami', include_in_schema=False)
    def whoami(key: Annotated[Key, Depends(server.caller)]) -> dict[str, Any]:
        address()
        return {'person': key.person_id, 'kind': key.kind, 'label': key.label, 'scopes': sorted(key.scopes)}

    @app.post('/v1/files/tickets', include_in_schema=False)
    def ticket(body: TicketIn, key: Annotated[Key, Depends(server.seeing)]) -> dict[str, Any]:
        """Opens the files of one item, for someone who may see it."""
        where = address()
        if body.upload is not None:
            opened = upload_shown(store, body.upload, key.person_id)
            if opened is None:
                raise HTTPException(404, 'no such file for you')
            upload, row = opened
            return {**make_ticket(store, 'view', row['owner_id'], key, upload['bundle'], upload=upload['id']),
                    'address': where, 'pages': None}
        if body.question is not None:
            row = question_shown(store, body.question, key.person_id)
            if row is None:
                raise HTTPException(404, 'no such question for you, or it has no files')
            # As below: the question's owner, whatever bundle it names.
            shown = json.loads(row['files'])['bundle']
            return {**make_ticket(store, 'view', row['owner_id'], key, shown, question=row['id']), 'address': where,
                    'pages': server.files.pages if server.files else None}
        target, _ = server.visible_target(body.target, key)
        item = store.item(body.target, body.item)
        bundle = None if item is None else bundle_of(item)
        if bundle is None:
            raise HTTPException(404, 'no such item, or it has no files')
        # The owner is the session's, never taken from the item: naming
        # someone else's bundle in one's own item opens nothing.
        return {**make_ticket(store, 'view', target['person_id'], key, bundle, body.target), 'address': where,
                'pages': server.files.pages if server.files else None}

    @app.get('/v1/files/templates', include_in_schema=False)
    def templates(key: Annotated[Key, Depends(server.managing)]) -> dict[str, Any]:
        """The pages this person kept."""
        address()
        assert server.files is not None
        return server.files.call(store, 'GET', f'/v1/state/templates?owner={key.person_id}')

    @app.post('/v1/files/templates', include_in_schema=False)
    def keep_page(body: KeepPageIn, key: Annotated[Key, Depends(server.managing)]) -> dict[str, Any]:
        """The owner keeps a page their tool made. Which page it is, is read
        from the item as it is here, not taken from the caller."""
        address()
        assert server.files is not None
        files: Any = None
        if body.question is not None:
            row = store.stakeholder_question(body.question)
            if row is not None and row['owner_id'] == key.person_id and row['files'] is not None:
                files = json.loads(row['files'])
        else:
            target = store.target(body.target)
            item = store.item(body.target, body.item) if target is not None and target['person_id'] == key.person_id else None
            files = None if item is None else (item.get('content') or {}).get('files')
        page = files.get('page') if isinstance(files, dict) else None
        items = files.get('items') if isinstance(files, dict) else None
        if not isinstance(page, dict) or not isinstance(items, list) or page.get('template'):
            raise HTTPException(404, 'no such item of yours, or it has no new page')
        said: dict[str, Any] = {'owner': key.person_id, 'bundle': files.get('bundle'), 'digest': page.get('digest'),
                                'number': sum(1 for one in items if isinstance(one, dict) and one.get('digest'))}
        if body.name is not None:
            said |= {'name': body.name.strip() or 'Template', 'about': body.about.strip()}
        elif page.get('changes'):
            said['template'] = page['changes']
        else:
            raise HTTPException(400, 'a template needs a name')
        kept = server.files.call(store, 'POST', '/v1/state/templates', said)
        store.audit('files.template', person_id=key.person_id, key_id=key.id,
                    detail={'template': kept['id'], 'digest': kept['digest']})
        return kept

    @app.post('/v1/files/tickets/check', include_in_schema=False)
    def check(body: CheckIn) -> dict[str, Any]:
        """For Havresac. It needs no key: the ticket is what is being asked about."""
        address()
        found = read_ticket(store, body.ticket)
        if found is None:
            raise HTTPException(401, 'unknown, ended or out of date')
        return found

    @app.post('/v1/files/in-use', include_in_schema=False)
    def in_use(body: InUseIn, request: Request) -> dict[str, Any]:
        """For Havresac: which of these bundles an item of a session still
        running points to, or a stakeholder question not yet closed. The
        latter are `shown` too: people other than their owner see them, so
        they are kept no longer than what is shared. It needs no key: a bundle's id is a long random
        value, and all this says of one is whether something waits on it."""
        address()
        server.knock(request)
        # What stakeholders sent in waits with its question, for its owner alone.
        waiting, shown = store.bundles_waiting() | store.bundles_sent_in(), store.bundles_shown()
        asked = [(one.bundle, one.owner) for one in body.bundles]
        return {'inUse': [one[0] for one in asked if one in waiting or one in shown],
                'shown': [one[0] for one in asked if one in shown]}

    @app.get('/docket/files', include_in_schema=False)
    def everything_stored(request: Request) -> RedirectResponse:
        """Opens Havresac's page of everything a person has stored there. The
        ticket goes after the #, which no server is sent and no log keeps."""
        try:
            key = server.managing(server.caller(request, None, request.cookies.get('docket_key')))
        except HTTPException:
            return RedirectResponse('/docket', status_code=303)
        if server.files is None:
            return RedirectResponse('/docket', status_code=303)
        made = make_ticket(store, 'manage', key.person_id, key)
        return RedirectResponse(f"{server.files.address}/stored#{made['ticket']}", status_code=303,
                                headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})


# -- passing on what Havresac has to say --------------------------------------------------


class Files:
    """The Havresac this server works with: `address` as browsers reach it,
    `inner` as this server does; `pages`: where it shows pages tools made."""

    def __init__(self, address: str, inner: str | None = None, transport: httpx2.BaseTransport | None = None,
                 pages: str | None = None) -> None:
        self.address = address.rstrip('/')
        self.pages = pages.rstrip('/') if pages else None
        self.http = httpx2.Client(base_url=(inner or address).rstrip('/'), timeout=10.0, transport=transport)

    def close(self) -> None:
        self.http.close()

    def call(self, store: Store, method: str, path: str, body: Any = None) -> dict[str, Any]:
        """Asks Havresac for something on a person's behalf, and passes on
        what it says when it won't."""
        bearer = {'Authorization': f"Bearer {make_ticket(store, 'server', 0)['ticket']}"}
        try:
            answer = self.http.request(method, path, headers=bearer, json=body)
            said = answer.json()
        except (httpx2.HTTPError, ValueError) as error:
            log.warning('Havresac could not be asked: %s', error)
            raise HTTPException(503, 'the file service can\'t be asked just now: try again') from None
        if answer.status_code in (400, 404, 409, 415, 422, 507):
            raise HTTPException(answer.status_code, str(said.get('detail')))
        if answer.status_code != 200:
            raise HTTPException(503, 'the file service can\'t be asked just now: try again')
        return said

    def pass_on(self, store: Store, push: Pusher) -> None:
        """Once an hour: tells people what Havresac wants them told, and the
        server's watcher when it has stopped cleaning up."""
        bearer = {'Authorization': f"Bearer {make_ticket(store, 'server', 0)['ticket']}"}
        first = store.noted(FIRST_ASKED)
        if first is None:
            first = str(store.now())
            store.note(FIRST_ASKED, first)
        try:
            answer = self.http.get('/v1/state', headers=bearer)
            answer.raise_for_status()
            said = answer.json()
            store.note(FIRST_ASKED, str(store.now()))
        except (httpx2.HTTPError, ValueError) as error:
            log.warning('Havresac could not be asked: %s', error)
            self._warn(store, push, store.now() - float(first), 'The file service has not answered')
            return
        self._warn(store, push, store.now() - float(said['tidiedAt']), 'The file service has not cleaned up')
        together: dict[int, list[dict[str, Any]]] = {}
        for notice in said['notices']:
            together.setdefault(int(notice['owner']), []).append(notice)
        for owner, notices in together.items():
            if store.person(owner) is None:
                continue
            soonest = min((float(one['goesAt']) for one in notices if one['goesAt'] is not None), default=None)
            if soonest is None:
                words = 'Some files are being kept until you remove them. See Files in your docket.'
            else:
                day = time.strftime('%d %B', time.gmtime(soonest)).lstrip('0')
                words = f'Files you asked to hear about go on {day}. See Files in your docket to keep them longer.'
            item = {'id': 'files', 'kind': 'task', 'title': words, 'meta': {'ifUnanswered': 'blocked'}}
            if push.notify(owner, [item], '', None, 'files'):
                for one in notices:
                    self.http.post('/v1/state/told', headers=bearer, json={'id': one['id'], 'goesAt': one['goesAt']})

    def _warn(self, store: Store, push: Pusher, late: float, words: str) -> None:
        if late < CLEANING_LATE:
            store.note(WARNED, None)
            return
        watcher, warned = store.noted('backup_watcher'), store.noted(WARNED)
        if watcher is None or (warned is not None and store.now() - float(warned) < WARN_AGAIN):
            return
        item = {'id': 'files', 'kind': 'task', 'title': f'{words} for {int(late // 86400)} days.',
                'meta': {'ifUnanswered': 'blocked'}}
        if push.notify(int(watcher), [item], '', None, 'files'):
            store.note(WARNED, str(store.now()))
