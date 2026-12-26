"""What a person's clients read: the sessions they may see, and each change as it
happens."""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
import asyncio
import time
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from ..hub import lists_of
from ..models import API, Hello, Muted, MuteIn, Targets
from ..store import Key, project_of, same_project
from .server import Server

HEARTBEAT = 25.0


def add(app: FastAPI, server: Server) -> None:
    store = server.store
    hub = server.hub
    seeing = server.seeing

    @app.get('/v1/targets', response_model=Targets)
    def list_targets(key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        return {'targets': [{**server.view_for(target, access), 'items': server.items_with_answers(target['id']),
                             'decided': server.decided_for(target, access, key.person_id)}
                            for target, access in store.visible_targets(key.person_id)]}

    @app.get('/v1/events')
    async def events(
        request: Request,
        key: Annotated[Key, Depends(server.streaming)],
        maxSeconds: Annotated[float | None, Query(gt=0)] = None,
    ) -> StreamingResponse:
        # A key for issue lists hears of those alone: the docket's events are
        # never put on its stream.
        whose = key.person_id if 'see' in key.scopes else lists_of(key.person_id)
        queue = hub.subscribe(whose)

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
                        return  # Too far behind, or may see other things now: the client connects again.
                    # The key was checked when the stream opened. Checked again
                    # before anything more goes out, so revoking it (here or by
                    # command) or its expiry ends the stream too.
                    if not store.key_works(key.id):
                        return
                    yield message
            finally:
                hub.unsubscribe(whose, queue)

        return StreamingResponse(stream(), media_type='text/event-stream',
                                 headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})

    @app.put('/v1/targets/{target_id}/mute', response_model=Muted)
    def mute(target_id: str, body: MuteIn, key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        """Mutes or unmutes notifications from a project shared with this
        person: every session of that project, now and later. Its items still
        show; only the notifications stop."""
        target, access = server.visible_target(target_id, key)
        if access['role'] == 'owner':
            raise HTTPException(400, 'this is your own project: choose what notifies each device in its settings')
        store.set_muted(key.person_id, target, body.muted)
        server.badges_later([key.person_id])
        # Every session of the project shows the change, in each open client.
        for other in store.targets_of(target['person_id']):
            now = store.access_to(other, key.person_id)
            if now is not None and other['machine'] == target['machine'] and same_project(project_of(other), project_of(target)):
                hub.publish(key.person_id, 'target', server.view_for(other, now))
        return {'muted': body.muted}
