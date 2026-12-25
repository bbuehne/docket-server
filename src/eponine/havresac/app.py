"""Havresac's HTTP interface: files, for any tool and the people it works for.

A **tool** sends its Eponine key and puts files here. A **browser** brings a
ticket, which Eponine gives to a person who may see them. There are no cookies
here, so a page elsewhere can't use anybody's sign-in to reach a file.
"""

import asyncio
import contextlib
import hashlib
import html
import json
import logging
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable
from importlib import resources
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.exceptions import HTTPException as AnyHTTPException

from ..bodycap import BodyCap
from ..callers import address_of
from . import digest, types
from .config import Settings
from .issuer import Caller, Issuer, Ticket, Unreachable
from .messages import MAX_FILES, BundleIn, KeepIn, PiecesIn, TemplateEditIn, TemplateIn, ToldIn
from .shelf import BUNDLE_ID, FOR_GOOD, Refused, Shelf, gone_from_here
from .templates import Templates, tool_view

log = logging.getLogger(__name__)

API = 1
TIDY_EVERY = 3600.0
#: Requests a minute for one key or ticket. A 200 MB file is 50 pieces.
RATE_PER_MINUTE = 1200
#: Keys and tickets that don't check out, allowed a minute from one address.
MISSES_PER_MINUTE = 60

#: On a file: never run, never guessed to be something else, shown on any page
#: that holds a ticket, and kept by no cache on the way.
FILE_HEADERS = {
    'X-Content-Type-Options': 'nosniff',
    'Cache-Control': 'private, no-store',
    'Cross-Origin-Resource-Policy': 'cross-origin',
    'Referrer-Policy': 'no-referrer',
    'X-Robots-Tag': 'noindex, nofollow',
}
FILE_POLICY = "default-src 'none'; frame-ancestors 'none'; sandbox"
#: Without `sandbox` for a PDF: browsers' own readers don't open under it. And
#: any page may frame one, as any may show a picture: it takes a ticket.
PDF_POLICY = "default-src 'none'"
#: On a page a tool made: it runs in a frame of its own with no name, so it
#: has no sign-in, storage or page of ours within reach. It loads nothing but
#: the files it was made for and sends nothing anywhere. {files}: where those are.
MADE_POLICY = ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
               "img-src data: blob: {files}; media-src data: blob: {files}; font-src data:; connect-src 'none'; "
               "form-action 'none'; base-uri 'none'; webrtc 'block'")
PAGE_HEADERS = {
    'Content-Security-Policy': ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                                "img-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'; "
                                "frame-ancestors 'none'"),
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'X-Robots-Tag': 'noindex, nofollow',
    'Cache-Control': 'no-cache',
}
PAGE_FILES = {'stored.js': 'text/javascript; charset=utf-8', 'stored.css': 'text/css; charset=utf-8'}


class Limits:
    """How often each may call, in a sliding minute."""

    def __init__(self) -> None:
        self._stamps: dict[str, list[float]] = defaultdict(list)

    def spend(self, who: str, most: int) -> None:
        now = time.monotonic()
        recent = [at for at in self._stamps[who] if at > now - 60]
        if len(recent) >= most:
            raise Refused(429, 'slow_down', 'too many requests: slow down')
        recent.append(now)
        self._stamps[who] = recent
        if len(self._stamps) > 5000:
            for name in [name for name, stamps in self._stamps.items() if stamps[-1] <= now - 60]:
                del self._stamps[name]


def create_app(folder: str | Path, settings: Settings, issuer: Issuer | None = None,
               now: Callable[[], float] = time.time, behind_proxy: bool = False, cloudflare: bool = False,
               shelf: Shelf | None = None) -> FastAPI:
    shelf = shelf or Shelf(folder, settings, now=now)
    kept = Templates(shelf)
    asked = issuer or Issuer(settings.server.eponine)
    limits = Limits()

    def tend() -> None:
        """Asks Eponine what is still in use, then deletes what is due. When
        Eponine can't be asked, nothing is deleted: a question may still be
        waiting on it."""
        here = [(row['id'], row['owner']) for row in shelf.here()]
        shelf.note_uses([bundle for bundle, _ in here], *asked.in_use(here))
        shelf.tidy()

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        shelf.tidied_at()

        async def tend_now_and_then() -> None:
            while True:
                try:
                    await asyncio.to_thread(tend)
                except Unreachable as error:
                    log.warning('nothing was cleaned up, since Eponine could not be asked: %s', error)
                except Exception:
                    log.exception('cleaning up failed')
                await asyncio.sleep(TIDY_EVERY)

        task = asyncio.create_task(tend_now_and_then())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            asked.close()
            shelf.close()

    app = FastAPI(title='Havresac', version=version('eponine'), lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.state.shelf = shelf
    app.state.tend = tend
    app.add_middleware(BodyCap, limit=digest.PIECE + 1024)
    pages_host = None if settings.server.pages is None else settings.server.pages.partition('://')[2]

    @app.middleware('http')
    async def apart(request: Request, go_on: Callable[[Request], Awaitable[Response]]) -> Response:
        """Tools' pages are at their own address and nowhere else, and nothing else is there."""
        is_there = pages_host is not None and request.headers.get('host', '').lower() == pages_host
        if is_there != request.url.path.startswith('/made/'):
            return nothing_here()
        return await go_on(request)

    @app.exception_handler(Refused)
    def refused(request: Request, error: Refused) -> Response:
        if for_a_person(request):
            if error.status == 401:
                return message(401, 'This link has run out', 'A link to a file works for a few hours.',
                               'Open the file again from where you found it.')
            if error.status == 404:
                return nothing_here()
            return message(error.status, 'That did not work', 'The file can\'t be opened just now.', 'Try again in a minute.')
        return JSONResponse({'code': error.code, 'detail': str(error)}, status_code=error.status, headers=OPEN)

    @app.exception_handler(Unreachable)
    def unreachable(request: Request, error: Unreachable) -> Response:
        log.warning('Eponine could not be asked: %s', error)
        if for_a_person(request):
            return message(503, 'That did not work', 'The file can\'t be opened just now.', 'Try again in a minute.')
        return JSONResponse({'code': 'try_later', 'detail': 'the server that knows you can\'t be asked just now'},
                            status_code=503, headers=OPEN)

    @app.exception_handler(AnyHTTPException)
    def not_a_page(request: Request, error: AnyHTTPException) -> Response:
        if error.status_code == 404 and for_a_person(request):
            return nothing_here()
        return JSONResponse({'detail': error.detail}, status_code=error.status_code, headers=error.headers)

    @app.exception_handler(RequestValidationError)
    def malformed(request: Request, error: RequestValidationError) -> JSONResponse:
        first = error.errors()[0]
        where = ' '.join(str(part) for part in first['loc'] if part != 'body')
        return JSONResponse({'code': 'malformed', 'detail': f"{where}: {first['msg']}"}, status_code=422, headers=OPEN)

    # -- who is asking ---------------------------------------------------------

    def bearer(request: Request, authorization: str | None) -> str:
        if authorization is None or not authorization.startswith('Bearer '):
            raise Refused(401, 'no_key', 'a key is needed: Authorization: Bearer <key>')
        return authorization.removeprefix('Bearer ').strip()

    def checked(request: Request, secret: str, check: Callable[[str], Any]) -> Any:
        who = address_of(request, behind_proxy, cloudflare)
        limits.spend(hashlib.sha256(secret.encode('utf-8', 'replace')).hexdigest(), RATE_PER_MINUTE)
        found = check(secret) if len(secret) <= 2000 and secret.isascii() and secret.isprintable() else None
        if found is None:
            limits.spend(f'miss:{who}', MISSES_PER_MINUTE)
            raise Refused(401, 'no_permission', 'this key or ticket is unknown, ended or out of date')
        return found

    def as_tool(request: Request, authorization: Annotated[str | None, Header()] = None) -> Caller:
        """A session's key: it puts files here for its own person."""
        caller: Caller = checked(request, bearer(request, authorization), asked.caller)
        if caller.kind != 'session':
            raise Refused(403, 'no_permission', 'this needs a session key')
        return caller

    def ticket_of(request: Request, ticket: str, *kinds: str) -> Ticket:
        found: Ticket = checked(request, ticket, asked.ticket)
        if found.expires_at <= now():
            raise Refused(401, 'no_permission', 'this key or ticket is unknown, ended or out of date')
        if found.kind not in kinds:
            raise Refused(403, 'no_permission', 'this ticket is not for that')
        return found

    def as_owner(request: Request, authorization: Annotated[str | None, Header()] = None) -> Ticket:
        return ticket_of(request, bearer(request, authorization), 'manage')

    def as_sender(bundle: str, request: Request, authorization: Annotated[str | None, Header()] = None) -> Ticket:
        """A stakeholder's browser, sending in the one file its ticket names."""
        ticket = ticket_of(request, bearer(request, authorization), 'add')
        if ticket.bundle != bundle or ticket.file is None:
            raise gone_from_here()
        return ticket

    def of_tools(bundle: str, caller: Caller) -> Any:
        """A bundle its person's tools put here. What other people sent in is
        missing to them: a session gets that from its owner, or not at all."""
        row = shelf.owned(bundle, caller.person)
        if row['sent_by'] is not None:
            raise gone_from_here()
        return row

    def as_eponine(request: Request, authorization: Annotated[str | None, Header()] = None) -> Ticket:
        return ticket_of(request, bearer(request, authorization), 'server')

    # -- what each sees ----------------------------------------------------------

    def bundle_view(row: Any, for_tool: bool = False, for_owner: bool = False) -> dict[str, Any]:
        files = []
        for one in shelf.files_of(row['id']):
            file = {'number': one['number'], 'label': one['label'], 'type': one['type'], 'size': one['size'],
                    'digest': one['digest'], 'state': one['state'], 'why': one['why'], 'changedAt': one['changed_at']}
            if for_tool:
                file['missing'] = shelf.missing(one)
            files.append(file)
        view = {'id': row['id'], 'title': row['title'], 'note': row['note'], 'madeAt': row['made_at'],
                'goesAt': None if row['gone_at'] else shelf.goes_at(row), 'goneAt': row['gone_at'], 'files': files}
        if for_owner:
            view |= {'project': row['project'], 'madeBy': row['made_by'], 'notice': bool(row['wants_notice']),
                     'isSentIn': row['sent_by'] is not None, 'keptForGood': row['kept_until'] == FOR_GOOD, 'reason': reason_of(row)}
        return view

    def reason_of(row: Any) -> str:
        if row['kept_until'] is not None and (row['kept_until'] == FOR_GOOD or row['kept_until'] > now()):
            return 'kept'
        if row['used_at'] is None:
            return 'shared'
        return 'waiting' if row['released_at'] is None else 'settled'

    def seen(bundle: str) -> Any:
        row = shelf.bundle(bundle) if BUNDLE_ID.match(bundle) else None
        if row is None:
            raise gone_from_here()
        return row

    # -- calls --------------------------------------------------------------------

    @app.get('/v1/health')
    def health() -> dict[str, Any]:
        return {'ok': True, 'api': API, 'version': version('eponine')}

    @app.get('/v1/limits')
    def limits_now() -> JSONResponse:
        """What is taken here, so no other program keeps a copy of it."""
        return JSONResponse({
            'api': API,
            'fileBytes': settings.file_bytes,
            'files': MAX_FILES,
            'digest': digest.METHOD,
            'pieceBytes': digest.PIECE,
            'types': types.endings(list(settings.types.attached)),
            # What stakeholders may send in, which is less.
            'uploads': {'fileBytes': settings.upload_bytes, 'types': types.endings(list(settings.types.uploaded))},
            # A page of a tool's own to show them in; null: not taken here.
            'page': None if settings.server.pages is None else {'type': types.PAGE, 'bytes': types.PAGE_BYTES},
        }, headers=OPEN)

    @app.put('/v1/bundles/{bundle}')
    def put_bundle(bundle: str, body: BundleIn, caller: Annotated[Caller, Depends(as_tool)]) -> dict[str, Any]:
        if not BUNDLE_ID.match(bundle):
            raise Refused(422, 'malformed', 'a bundle id is 26 to 64 lower-case letters and digits, made at random')
        said = body.model_dump()
        fingerprint = hashlib.sha256(json.dumps(said, sort_keys=True).encode('utf-8')).hexdigest()
        shelf.add(bundle, caller.person, caller.label, fingerprint, body.title, body.note, body.project, said['files'],
                  body.attached)
        return bundle_view(of_tools(bundle, caller), for_tool=True)

    @app.get('/v1/bundles/{bundle}')
    def get_bundle(bundle: str, caller: Annotated[Caller, Depends(as_tool)]) -> dict[str, Any]:
        return bundle_view(of_tools(bundle, caller), for_tool=True)

    @app.put('/v1/bundles/{bundle}/files/{number}/pieces/{piece}')
    async def put_piece(bundle: str, number: int, piece: int, request: Request,
                        caller: Annotated[Caller, Depends(as_tool)]) -> dict[str, Any]:
        """One piece of a file, its bytes as the whole body."""
        of_tools(bundle, caller)
        return await asyncio.to_thread(take, bundle, caller.person, number, piece, await request.body())

    def take(bundle: str, owner: int, number: int, piece: int, data: bytes) -> dict[str, Any]:
        shelf.take_piece(bundle, owner, number, piece, data, hashlib.sha256(data).hexdigest())
        row = shelf.file(bundle, number)
        return {'state': row['state'], 'missing': shelf.missing(row)}

    @app.put('/v1/uploads/{bundle}')
    def start_upload(bundle: str, body: PiecesIn, sender: Annotated[Ticket, Depends(as_sender)]) -> JSONResponse:
        """A file from a stakeholder: announced here, or taken up again where it
        stopped. What it is comes from the ticket; its pieces must be that file's."""
        said = sender.file
        assert said is not None
        file = {'label': said.name, 'name': said.name, 'type': said.type, 'size': said.size, 'digest': said.digest,
                'pieces': body.pieces}
        shelf.add(bundle, sender.owner, said.sender_name, said.digest, said.title, '', said.project, [file], True, said.sender)
        row = shelf.file(bundle, 0)
        return JSONResponse({'state': row['state'], 'missing': shelf.missing(row)}, headers=OPEN)

    @app.put('/v1/uploads/{bundle}/pieces/{piece}')
    async def put_upload_piece(bundle: str, piece: int, request: Request,
                               sender: Annotated[Ticket, Depends(as_sender)]) -> JSONResponse:
        return JSONResponse(await asyncio.to_thread(take, bundle, sender.owner, 0, piece, await request.body()), headers=OPEN)

    @app.options('/v1/uploads/{bundle}')
    @app.options('/v1/uploads/{bundle}/pieces/{piece}')
    def upload_asked_first() -> Response:
        return Response(status_code=204, headers={**OPEN, 'Access-Control-Allow-Methods': 'PUT',
                                                  'Access-Control-Allow-Headers': 'Authorization, Content-Type',
                                                  'Access-Control-Max-Age': '3600'})

    @app.delete('/v1/bundles/{bundle}')
    def withdraw(bundle: str, caller: Annotated[Caller, Depends(as_tool)]) -> dict[str, Any]:
        """A tool takes back what it attached by mistake."""
        of_tools(bundle, caller)
        _remove(bundle, 'withdrawn')
        return {'gone': True}

    def _remove(bundle: str, why: str) -> None:
        try:
            shelf.remove(bundle, why)
        except OSError:
            log.exception('bundle %s could not be deleted', bundle)
            raise Refused(503, 'try_later', 'a file could not be deleted just now: try again') from None

    @app.get('/v1/templates')
    def templates(caller: Annotated[Caller, Depends(as_tool)]) -> dict[str, Any]:
        """The pages this tool's person kept, for it to use again."""
        return {'templates': [tool_view(row) for row in kept.of(caller.person)]}

    @app.get('/v1/templates/{template}/page')
    def template_page(template: str, caller: Annotated[Caller, Depends(as_tool)]) -> Response:
        """What it is made of, for a tool to make a new version from. Never as a page."""
        return FileResponse(kept.page(template, caller.person), media_type='text/plain; charset=utf-8',
                            headers={**FILE_HEADERS, 'Content-Security-Policy': FILE_POLICY})

    @app.get('/v1/view')
    def view(request: Request, authorization: Annotated[str | None, Header()] = None) -> JSONResponse:
        """The bundle a ticket opens, for a page elsewhere to show."""
        ticket = ticket_of(request, bearer(request, authorization), 'view')
        row = seen(ticket.bundle)
        if row['owner'] != ticket.owner:
            raise gone_from_here()
        return JSONResponse(bundle_view(row), headers=OPEN)

    @app.options('/v1/view')
    def view_asked_first() -> Response:
        """A browser asks before it sends a ticket from another page."""
        return Response(status_code=204, headers={**OPEN, 'Access-Control-Allow-Methods': 'GET',
                                                  'Access-Control-Allow-Headers': 'Authorization',
                                                  'Access-Control-Max-Age': '3600'})

    @app.api_route('/f/{bundle}/{number}', methods=['GET', 'HEAD'])
    def send_file(bundle: str, number: int, request: Request, t: Annotated[str, Query()] = '',
                  save: Annotated[bool, Query()] = False) -> Response:
        """A file, whole or the part a player asks for. The ticket is in the
        address, since a player can send no header of ours."""
        ticket = ticket_of(request, t, 'view', 'manage')
        row = seen(bundle)
        if row['owner'] != ticket.owner or (ticket.kind == 'view' and ticket.bundle != bundle):
            raise gone_from_here()
        file = shelf.file(bundle, number)
        path = shelf.path(bundle, number)
        if file['state'] != 'ready' or file['type'] == types.PAGE or not path.is_file():
            raise gone_from_here()
        how = 'attachment' if save else 'inline'
        policy = PDF_POLICY if file['type'] == 'application/pdf' else FILE_POLICY
        return FileResponse(path, media_type=file['type'], headers={
            **FILE_HEADERS, 'Content-Security-Policy': policy,
            'Content-Disposition': f"{how}; filename*=UTF-8''{quote(file_name(file), safe='')}"})

    @app.get('/made/{bundle}/{number}')
    def send_page(bundle: str, number: int, request: Request, t: Annotated[str, Query()] = '') -> Response:
        """A page a tool made, for the review page to frame."""
        ticket = ticket_of(request, t, 'view')
        if ticket.bundle != bundle or seen(bundle)['owner'] != ticket.owner:
            raise gone_from_here()
        file, path = shelf.file(bundle, number), shelf.path(bundle, number)
        if file['state'] != 'ready' or file['type'] != types.PAGE or not path.is_file():
            raise gone_from_here()
        return as_page(path)

    @app.get('/made/template/{template}/{digest_of}')
    def send_template(template: str, digest_of: str, request: Request, t: Annotated[str, Query()] = '') -> Response:
        """A page its owner kept, for a question that names it by its digest."""
        return as_page(kept.page(template, ticket_of(request, t, 'view').owner, digest_of))

    def as_page(path: Path) -> Response:
        return FileResponse(path, media_type='text/html; charset=utf-8', headers={
            **FILE_HEADERS, 'Content-Security-Policy': MADE_POLICY.format(files=settings.server.address)})

    def file_name(file: Any) -> str:
        """What a saved copy is called: the last part of the name it came
        with, else its label, with the ending its type has."""
        name = (file['name'] or file['label']).replace('\\', '/').rsplit('/', 1)[-1].strip('. ') or 'file'
        fitting = [ending for ending, kind in types.endings(list(types.FAMILIES)).items() if kind == file['type']]
        return name if name.rpartition('.')[2].lower() in fitting else f'{name}.{fitting[0]}'

    # -- the owner's page: everything stored ------------------------------------------

    @app.get('/v1/stored')
    def stored(owner: Annotated[Ticket, Depends(as_owner)]) -> dict[str, Any]:
        rows = shelf.here(owner.owner)
        views = [bundle_view(row, for_owner=True) for row in rows]
        made = [{**tool_view(row), 'version': row['version'], 'versions': [
            {'number': one['number'], 'madeAt': one['made_at'], 'size': one['size']} for one in kept.versions(row['id'])]}
            for row in kept.of(owner.owner)]
        return {'bundles': views, 'templates': made,
                'usedBytes': sum(file['size'] for one in views for file in one['files'] if file['state'] in ('ready', 'waiting'))
                + sum(one['size'] for template in made for one in template['versions']),
                'totalBytes': settings.person_bytes, 'longerDays': list(settings.keep.longer_choices_days),
                'noticeDays': settings.keep.notice_days}

    @app.post('/v1/stored/{bundle}/keep')
    def keep(bundle: str, body: KeepIn, owner: Annotated[Ticket, Depends(as_owner)]) -> dict[str, Any]:
        if shelf.owned(bundle, owner.owner)['gone_at'] is not None:
            raise gone_from_here()
        shelf.keep(bundle, body.keepDays, body.keepForGood, body.notice)
        return bundle_view(shelf.owned(bundle, owner.owner), for_owner=True)

    @app.delete('/v1/stored/{bundle}')
    def delete_now(bundle: str, owner: Annotated[Ticket, Depends(as_owner)]) -> dict[str, Any]:
        shelf.owned(bundle, owner.owner)
        _remove(bundle, 'deleted')
        return {'gone': True}

    @app.post('/v1/stored/templates/{template}')
    def change_template(template: str, body: TemplateEditIn, owner: Annotated[Ticket, Depends(as_owner)]) -> dict[str, Any]:
        kept.change(template, owner.owner, body.name, body.about, body.version)
        return tool_view(kept.owned(template, owner.owner))

    @app.delete('/v1/stored/templates/{template}')
    def delete_template(template: str, owner: Annotated[Ticket, Depends(as_owner)]) -> dict[str, Any]:
        kept.remove(template, owner.owner)
        return {'gone': True}

    @app.get('/')
    def home() -> Response:
        return message(200, 'Havresac', 'This is where files wait for the people they are meant for: recordings, pictures, '
                       'documents and videos.', 'There is nothing to browse here. A file opens from the place it was '
                       'shared with you, and is deleted once it is no longer needed.')

    @app.get('/stored')
    def stored_page() -> Response:
        return page_file('stored.html', 'text/html; charset=utf-8')

    @app.get('/page/{name}')
    def page_asset(name: str) -> Response:
        if name not in PAGE_FILES:
            raise HTTPException(404, 'no such file')
        return page_file(name, PAGE_FILES[name])

    def page_file(name: str, kind: str) -> Response:
        data = resources.files('eponine').joinpath('havresac', 'page', name).read_bytes()
        return Response(data.replace(b'\r\n', b'\n'), media_type=kind, headers=PAGE_HEADERS)

    @app.get('/robots.txt')
    def robots() -> Response:
        return Response('User-agent: *\nDisallow: /\n', media_type='text/plain')

    # -- what Eponine asks -----------------------------------------------------------

    @app.get('/v1/state')
    def state(_: Annotated[Ticket, Depends(as_eponine)]) -> dict[str, Any]:
        """Whether cleaning up goes well, and whom to tell of what: Eponine
        knows people's devices, Havresac doesn't."""
        return {'tidiedAt': shelf.tidied_at(), 'notices': shelf.notices()}

    @app.get('/v1/state/uploads/{bundle}')
    def upload_state(bundle: str, _: Annotated[Ticket, Depends(as_eponine)]) -> dict[str, Any]:
        """Whether a file that was sent in is all here."""
        row = seen(bundle)
        if row['sent_by'] is None:
            raise gone_from_here()
        return {'state': shelf.file(bundle, 0)['state']}

    @app.delete('/v1/state/uploads/{bundle}')
    def take_upload_back(bundle: str, _: Annotated[Ticket, Depends(as_eponine)]) -> dict[str, Any]:
        """Its sender takes it back."""
        if seen(bundle)['sent_by'] is None:
            raise gone_from_here()
        _remove(bundle, 'withdrawn')
        return {'gone': True}

    @app.get('/v1/state/templates')
    def templates_of(owner: int, _: Annotated[Ticket, Depends(as_eponine)]) -> dict[str, Any]:
        return {'templates': [tool_view(row) for row in kept.of(owner)]}

    @app.post('/v1/state/templates')
    def keep_template(body: TemplateIn, _: Annotated[Ticket, Depends(as_eponine)]) -> dict[str, Any]:
        """Its owner keeps a page, on Eponine's word that they are its owner."""
        if settings.server.pages is None:
            raise Refused(415, 'type_not_accepted', 'pages are not accepted here')
        return tool_view(kept.keep(body.owner, body.bundle, body.number, body.digest, body.name, body.about, body.template))

    @app.post('/v1/state/told')
    def told(body: ToldIn, _: Annotated[Ticket, Depends(as_eponine)]) -> dict[str, Any]:
        shelf.told(body.id, body.goesAt)
        return {'ok': True}

    return app


def for_a_person(request: Request) -> bool:
    """Whether a browser is opening this as a page, rather than a program or a
    player asking."""
    return not request.url.path.startswith('/v1/') and 'text/html' in request.headers.get('accept', '')


def message(status: int, title: str, words: str, more: str) -> Response:
    """A few words for whoever opened an address here. It names nobody."""
    page = resources.files('eponine').joinpath('havresac', 'page', 'message.html').read_text(encoding='utf-8')
    for name, text in (('title', title), ('words', words), ('more', more)):
        page = page.replace(f'{{{name}}}', html.escape(text))
    return Response(page, status_code=status, media_type='text/html; charset=utf-8', headers=PAGE_HEADERS)


def nothing_here() -> Response:
    return message(404, 'There is nothing here', 'The file has been deleted, or the address is not quite right.',
                   'Files are deleted once they are no longer needed.')


#: On what another page may read: a ticket is what opens it, so whose page asks
#: makes no difference, and no cookie is ever involved.
OPEN = {'Access-Control-Allow-Origin': '*', 'Cache-Control': 'no-store'}
