"""The HTTP API.

Two kinds of caller, told apart by their key. A **target** (a CC-Docket
session, another tool) connects, sends its queue, holds a request open for
responses, and reports what it made of each. A **client** (a phone page, a
desktop app, a dashboard) lists its person's targets, streams their changes, responds,
and settles what was held for review. A key acts for one person and never
reaches another person's targets.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable
from importlib.metadata import version
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .access import AccessGate
from .discord import DiscordNotices
from .models import API, Health
from .oidc import OidcProvider
from .push import Pusher
from .store import Store
from .api import (
    answers, clients, issue_lists, keys, machines, notifications, pages, sessions, sharing, signin, stakeholders, teams,
)
from .api.server import Server
from .backup import backup, is_due, warn_if_late

#: As pyproject.toml says it, the one place it is written.
VERSION = version('eponine')

log = logging.getLogger(__name__)

MAX_BODY = 1024 * 1024
PURGE_EVERY = 3600.0

#: In the order their paths are tried: the pages come last, since one of theirs
#: takes any path under /docket/.
CALLS = (sessions, clients, answers, signin, machines, keys, teams, sharing, stakeholders, notifications, issue_lists,
         pages)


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
    push = pusher or Pusher(store)
    push.store = store
    server = Server(store, push, discord or DiscordNotices(), access, oidc, behind_proxy, cloudflare)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async def purge_now_and_then() -> None:
            while True:
                # One failure (a locked database, a full disk) is said and
                # left: the next round tries again.
                try:
                    store.purge()
                    for person_id, project in store.forget_issue_lists():
                        server.hub.publish_lists(person_id, {'project': project})
                    server.badges_later(store.people_with_apps())  # Sessions taken for ended no longer count.
                except Exception:
                    log.exception('cleaning up failed')
                try:
                    if backups is not None and is_due(backups):
                        await asyncio.to_thread(backup, db_path, backups)
                except Exception:
                    log.exception('backing up to %s failed', backups)
                try:
                    await asyncio.to_thread(warn_if_late, store, push, backups)
                except Exception:
                    log.exception('checking on the backups failed')
                await asyncio.sleep(PURGE_EVERY)

        task = asyncio.create_task(purge_now_and_then())
        try:
            yield
            server.badge_pool.shutdown(wait=True)
        finally:
            task.cancel()
            push.close()
            store.close()

    app = FastAPI(title='Eponine', version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store
    app.state.badge_pool = server.badge_pool
    app.state.hub = server.hub
    app.add_middleware(BodyCap)

    @app.exception_handler(RequestValidationError)
    def failed_checks(request: Request, error: RequestValidationError) -> JSONResponse:
        """What failed and where, without repeating what was sent: that may be
        a password, or a number JSON can't carry back."""
        return JSONResponse({'detail': [{'type': one['type'], 'loc': list(one['loc']), 'msg': one['msg']}
                                        for one in error.errors()]}, status_code=422)

    @app.exception_handler(OverflowError)
    def too_large(request: Request, error: OverflowError) -> JSONResponse:
        """A whole number past 64 bits, which the database can't look for: no
        id or revision is that large."""
        return JSONResponse({'detail': 'a number in this request is too large'}, status_code=422)

    @app.get('/v1/health', response_model=Health)
    def health() -> dict[str, Any]:
        from .schema import formats

        return {'ok': True, 'api': API, 'version': VERSION, 'formats': formats()}

    for calls in CALLS:
        calls.add(app, server)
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
