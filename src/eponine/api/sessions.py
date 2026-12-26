"""What a session calls: connecting, sending its queue, taking the answers to it
and saying what became of them."""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
from typing import Annotated, Any

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query

from ..models import (
    API, Connected, ConnectIn, DecisionsSeen, DecisionsSeenIn, Devices, Ended, OutcomeIn, OutcomeTaken, QueueIn,
    QueueTaken, Responses,
    LeftSeen, LeftSeenIn, PassedOnSeen, PassedOnSeenIn,
)
from ..push import level_of
from ..store import Key, project_of
from .server import Server
from .stakeholders import decision_view, passed_view

#: The longest a target's request is held. Cloudflare ends a request after
#: about 100 seconds, so a target asks again well before that.
MAX_WAIT = 90.0

#: A response delivered this long ago with no outcome is offered again: the
#: target most likely lost it. Targets skip a response id they have seen.
REDELIVER_AFTER = 120.0

#: A response's states while it is still open: not yet settled.
OPEN = ('pending', 'delivered')


def add(app: FastAPI, server: Server) -> None:
    store = server.store
    hub = server.hub
    push = server.push
    deciding = server.deciding
    as_target = server.as_target

    @app.post('/v1/targets', response_model=Connected)
    def connect(body: ConnectIn, key: Annotated[Key, Depends(as_target)]) -> dict[str, Any]:
        if body.api != API:
            raise HTTPException(400, f'this server speaks api {API}, not {body.api}')
        target_id = store.connect_target(key, body.tool, body.session, body.name, body.cwd, body.root,
                                         body.repoRoot, body.machine, body.project, body.actions, body.origin)
        if body.service is not None:
            store.register_service(key.person_id, body.tool, body.service.name)
        target = server.owned_target(target_id, key)
        server.broadcast(target, 'target', None)
        for response_id in store.offer_again(target_id):
            server.announce_response(key.person_id, response_id)
        owner = store.person(key.person_id)
        # All of them, each time: a session that didn't get this reply connects
        # again, so what it lists needs no word back.
        decided = store.decisions_of(key.person_id, target['machine'], project_of(target))
        store.decisions_seen(target, [row['id'] for row in decided])
        return {'api': API, 'target': target_id, 'person': owner['name'] if owner else None,
                'devicesAt': store.devices_at(key.person_id),
                'decisions': [decision_view(store, row) for row in decided], 'drafts': store.drafts_of(target)}

    @app.put('/v1/targets/{target_id}/items', response_model=QueueTaken)
    def send_queue(target_id: str, body: QueueIn, key: Annotated[Key, Depends(as_target)],
                   background: BackgroundTasks) -> dict[str, Any]:
        target = server.owned_target(target_id, key)
        before = {item['id']: item for item in store.items_of(target_id)}
        with deciding:
            store.replace_items(target_id, [item.model_dump() for item in body.items])
            store.replace_decided(target_id, [one.model_dump() for one in body.decided])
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
                where = target['name'] if person_id == target['person_id'] else server.store_project_name(target)
                background.add_task(push.notify, person_id, arrived, where or target['name'], target_id,
                                    'docket', service)
        # Items came, went or changed: badges follow, after any notification
        # (which carries its own badge).
        background.add_task(push.update_badges, store.to_notify(target))
        server.announce_queue(target_id)
        return {'items': [{'id': item['id'], 'revision': item['revision']} for item in items],
                'decided': [{'id': one['id'], 'revision': one['revision']} for one in store.decided_of(target_id)]}

    @app.get('/v1/targets/{target_id}/responses', response_model=Responses)
    async def wait_for_responses(
        target_id: str,
        key: Annotated[Key, Depends(as_target)],
        wait: Annotated[float, Query(ge=0, le=MAX_WAIT)] = 60.0,
        drafts: Annotated[int | None, Query(ge=0)] = None,
    ) -> dict[str, Any]:
        target = server.owned_target(target_id, key)
        store.touch_target(target_id)

        def take() -> tuple[list[dict[str, Any]], list[Any], list[Any], list[dict[str, Any]]]:
            now = store.target(target_id)
            if now is None or now['ended_at'] is not None:
                # Nobody is there to get it: it waits for the session to
                # connect again, or goes to the project's next one.
                return [], [], [], []
            return (store.take_for_delivery(target_id, REDELIVER_AFTER), store.take_decisions(target, REDELIVER_AFTER),
                    store.take_passed_on(target, REDELIVER_AFTER), store.take_left(target, REDELIVER_AFTER))

        with hub.listening(target_id) as woken:
            waiting, decided, passed, left = take()
            is_news = drafts is not None and drafts != store.drafts_of(target)
            if not (waiting or decided or passed or left or is_news) and wait > 0:
                await woken(wait)
                if not store.key_works(key.id):
                    # Revoked while it waited: what came since is not for it.
                    raise HTTPException(401, 'unknown, revoked or expired key')
                waiting, decided, passed, left = take()
        for response in waiting:
            server.announce_response(key.person_id, response['id'])
        return {'responses': waiting, 'devicesAt': store.devices_at(key.person_id),
                'decisions': [decision_view(store, row) for row in decided],
                'passedOn': [passed_view(row) for row in passed], 'left': left,
                'drafts': store.drafts_of(target)}

    @app.post('/v1/targets/{target_id}/responses/{response_id}/outcome', response_model=OutcomeTaken)
    def report_outcome(target_id: str, response_id: str, body: OutcomeIn,
                       key: Annotated[Key, Depends(as_target)]) -> dict[str, Any]:
        server.owned_target(target_id, key)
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
        server.announce_response(key.person_id, response_id)
        return {'state': store.response(response_id)['state']}  # type: ignore[index]

    @app.post('/v1/targets/{target_id}/decisions/seen', response_model=DecisionsSeen)
    def decisions_seen(target_id: str, body: DecisionsSeenIn, key: Annotated[Key, Depends(as_target)]) -> dict[str, Any]:
        """A session has these decisions: don't offer them to it again."""
        return {'seen': store.decisions_seen(server.owned_target(target_id, key), body.ids)}

    @app.post('/v1/targets/{target_id}/passed-on/seen', response_model=PassedOnSeen)
    def passed_on_seen(target_id: str, body: PassedOnSeenIn, key: Annotated[Key, Depends(as_target)]) -> dict[str, Any]:
        """A session has these words: don't offer them to it again."""
        return {'seen': store.passed_on_seen(server.owned_target(target_id, key), body.ids)}

    @app.post('/v1/targets/{target_id}/left/seen', response_model=LeftSeen)
    def left_seen(target_id: str, body: LeftSeenIn, key: Annotated[Key, Depends(as_target)]) -> dict[str, Any]:
        """A session has told Claude of these votes, left for an earlier one:
        they are settled."""
        target = server.owned_target(target_id, key)
        with deciding:
            taken = store.left_seen(target, body.ids, key)
        for one in taken:
            server.announce_response(key.person_id, one['id'])
        for earlier in {one['target'] for one in taken}:
            server.announce_queue(earlier)
        return {'seen': len(taken)}

    @app.post('/v1/targets/{target_id}/end', response_model=Ended)
    def end(target_id: str, key: Annotated[Key, Depends(as_target)]) -> dict[str, Any]:
        target = server.owned_target(target_id, key)
        store.end_target(target_id, key)
        hub.wake_target(target_id)  # A read still open ends with the session.
        server.badges_later(store.to_notify(target))
        server.broadcast(store.target(target_id) or target, 'target', None)
        server.announce_queue(target_id)  # What could still be changed no longer can.
        return {'ended': True}

    @app.get('/v1/devices', response_model=Devices)
    def devices(key: Annotated[Key, Depends(as_target)]) -> dict[str, Any]:
        """The devices whose signed answers may reach this key's sessions, so a
        session can offer to trust one before any answer comes from it."""
        return {'devices': store.devices_for(key.person_id)}
