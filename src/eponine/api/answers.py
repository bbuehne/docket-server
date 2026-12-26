"""Answering: what a person says to an item, what is held for them to look at
first, and what they decide about that."""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException

from ..models import ResolveIn, RespondIn, Response as ResponseOut, Responses, Settings, SettingsIn
from ..signing import asked_digest, signed_text, verifies
from ..store import EXTRA_ACTIONS, Key, Store
from .server import Server


def add(app: FastAPI, server: Server) -> None:
    store = server.store
    deciding = server.deciding
    seeing = server.seeing
    answering = server.answering

    @app.post('/v1/targets/{target_id}/items/{item_id}/responses', response_model=ResponseOut)
    def respond(target_id: str, item_id: str, body: RespondIn,
                key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        target, access = server.visible_target(target_id, key)
        if not access['answer']:
            raise HTTPException(403, 'this project was shared with you to see, not to answer')
        if body.action == 'keep':
            item = store.item(target_id, item_id)
            if item is not None and item['status'] != 'assumed':
                raise HTTPException(400, 'only an item Claude moved on from can be cleared: answer this one instead')
        if body.action in EXTRA_ACTIONS and body.action not in target['actions'].split(','):
            raise HTTPException(409, 'this session can\'t take that yet: its CC-Docket, or other tool, needs an update')
        if body.action == 'decline':
            if access['role'] != 'owner':
                raise HTTPException(403, 'only the owner can leave a question unanswered')
            item = store.item(target_id, item_id)
            if item is not None and item['status'] == 'assumed':
                raise HTTPException(400, 'Claude already moved on from this one: keep what it went with instead')
        # Whose decisions this person may change: null is everyone's.
        whose = None if access['role'] == 'owner' else key.person_id
        if body.action == 'change' and whose is not None \
                and store.decision_to_change(target_id, item_id, whose) is None:
            raise HTTPException(403, 'only your own answer is yours to change, and only while the session keeps it')
        if body.action in ('answer', 'change') and not body.choices and body.text.strip() == '':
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
            same_session(target, body.origin)
            signed = signed_text(target_id, item_id, body.model_dump())
            if not verifies(registered['public_key'], signed, body.signature.value):
                raise HTTPException(400, 'the signature does not match the response')
            signature, signer, signer_key = body.signature.value, body.signature.key, registered['public_key']
        with deciding:
            shown_as_asked(answered_by(store, target_id, item_id, body.action), body.itemRevision, body.asked)
            state, conflict, reason = check(store, target_id, item_id, body, person['moved_on'] if person else 'review')
            if state == 'pending' and access['role'] == 'shared' and (not access['through'] or body.action == 'change'):
                # Someone else's answer is a prompt to the owner's Claude: it waits
                # for the owner's OK unless the share lets it through. A change
                # always waits: Claude may have built on the earlier answer.
                answerer = store.person(key.person_id)
                state, conflict = 'review', 'shared'
                did = 'changed their answer' if body.action == 'change' else 'answered'
                reason = f"{answerer['name'] if answerer else 'Someone'} {did}: waiting for {access['owner']}'s OK."
            response_id = store.add_response(
                target_id=target_id, item_id=item_id, item_revision=body.itemRevision, key=key, client=body.client,
                action=body.action,
                body=body.model_dump(exclude={'action', 'itemRevision', 'client', 'asCorrection', 'sentAt', 'nonce',
                                              'asked', 'origin', 'signature'}),
                signed=signed, signature=signature, signer=signer, signer_key=signer_key,
                as_correction=body.asCorrection, sent_at=body.sentAt, state=state, conflict=conflict, reason=reason,
            )
        # Told of before its session is woken: once it is, it has the response
        # within the moment, and that is told of too.
        server.announce_response(key.person_id, response_id)
        if state == 'pending':
            server.wake_for(target)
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
            if body.decision == 'send' and (response['conflict'] == 'shared' or response['action'] == 'change'
                                            or not (mine and access and access['through'])):
                raise HTTPException(403, 'only the owner can send this on')
            if body.decision == 'dismiss' and not mine:
                raise HTTPException(403, 'only the owner, or whoever sent it, can dismiss this')
        if body.decision == 'dismiss':
            # Held by the session, it may be applied at this moment: then the
            # session's word stands, and this says so.
            with deciding:
                was_open = store.settle(response_id, 'dismissed', key=key,
                                        only_from=('delivered',) if held else ('review',))
            if not was_open:
                current = store.response(response_id) or {}
                raise HTTPException(409, f'this response is {current.get("state")} now: too late to withdraw')
        else:
            with deciding:
                # Looked at again now that no other decision can be made:
                # another device may have dismissed it, or sent it, just now.
                response = store.response(response_id) or response
                if response['state'] != 'review':
                    raise HTTPException(409, f'this response is {response["state"]}, not held for review')
                resend(response, key, body)
        server.announce_response(key.person_id, response_id)
        if body.decision == 'send':
            server.wake_for(target)
        return store.response(response_id) or {}

    def resend(response: dict[str, Any], key: Key, body: ResolveIn) -> None:
        """The person has looked and says send it. Each conflict was a reason to
        look, not a reason to refuse, except one: an answer already with the
        session can't be taken back."""
        target_id, item_id = response['target'], response['item']
        item = answered_by(store, target_id, item_id, response['action'])
        # What will go out: a follow-up when nothing is left to answer, against
        # the item as it is now, as a correction. A signature must cover that.
        # A change the session refused is tried again as a change, for as long
        # as the decision is there. Declining says nothing as a follow-up.
        extra = response['action'] in EXTRA_ACTIONS
        if item is None and response['action'] == 'decline':
            raise HTTPException(409, 'the question is gone: there is nothing left to leave unanswered')
        action = ('followup' if item is None or (response['conflict'] == 'rejected' and not extra)
                  else response['action'])
        revision = response['itemRevision'] if item is None else item['revision']
        shown_as_asked(item, revision, body.asked)
        signed = signature = signer = signer_key = None
        if body.signature is not None:
            registered = store.signing_key(key.id)
            if registered is None or registered['fingerprint'] != body.signature.key:
                raise HTTPException(400, 'this device has no signing key with that fingerprint: register it first')
            if body.nonce is None:
                raise HTTPException(400, 'a signed resend needs a nonce')
            same_session(store.target(target_id), body.origin)
            signed = signed_text(target_id, item_id, {
                **response['body'], 'action': action, 'itemRevision': revision, 'client': response['client'],
                'asCorrection': True, 'sentAt': body.sentAt, 'nonce': body.nonce,
                'asked': body.asked, 'origin': body.origin})
            if not verifies(registered['public_key'], signed, body.signature.value):
                raise HTTPException(409, 'the signature does not match what would be sent (the item may have '
                                         'changed): look again'
                                         + (', or update the app if this keeps happening' if extra else ''))
            signature, signer, signer_key = body.signature.value, body.signature.key, registered['public_key']
        other = store.open_response_for(target_id, item_id)
        if other is not None and other['id'] != response['id']:
            if other['state'] == 'delivered':
                raise HTTPException(409, 'another answer to this item is already with the session')
            if not store.settle(other['id'], 'superseded', reason='The person chose another answer.', key=key,
                                only_from=('pending',)):
                raise HTTPException(409, 'another answer to this item is already with the session')
            server.announce_response(key.person_id, other['id'])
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


def answered_by(store: Store, target_id: str, item_id: str, action: str) -> dict[str, Any] | None:
    """What a response is to: a decision, for a change, else an item."""
    return store.decision_to_change(target_id, item_id) if action == 'change' else store.item(target_id, item_id)


def same_session(target: Any, origin: str | None) -> None:
    """Refuses a signature over another session's own id. A device that signs
    none is an older one: whether to take its answer is for the session."""
    if origin is not None and (target is None or origin != target['origin']):
        raise HTTPException(409, 'the session has another id than this device signed: reload, then look again')


def shown_as_asked(item: dict[str, Any] | None, revision: int, asked: str | None) -> None:
    """Refuses an answer to other words than the item's, at the revision it
    names. This finds a device's mistake early; the session checks for itself.
    A gone item, or one changed since, has nothing here to compare with."""
    if asked is None or item is None or item['revision'] != revision:
        return
    if asked != asked_digest(item):
        raise HTTPException(409, 'this device showed other words than the session asked: reload, then look again')


def check(store: Store, target_id: str, item_id: str, body: RespondIn, moved_on: str) -> tuple[str, str | None, str | None]:
    """Whether a new response can wait for its target, or must be held for the
    person to review first, and why."""
    item = answered_by(store, target_id, item_id, body.action)
    if item is None:
        return 'review', 'gone', (f'The session no longer keeps {item_id} to be changed.' if body.action == 'change'
                                  else f'{item_id} is no longer in the queue.')
    other = store.open_response_for(target_id, item_id)
    if other is not None:
        return 'review', 'pending', f'Another response to {item_id}, from {other["client"]}, is already waiting.'
    if body.itemRevision != item['revision']:
        return 'review', 'changed', f'{item_id} changed after it was read.'
    # Keeping what Claude went with is the one response to a moved-on item
    # that is no correction, so it needs no second look.
    if item.get('status') == 'assumed' and not body.asCorrection and moved_on == 'review' and body.action != 'keep':
        went = item.get('meta', {}).get('assumption')
        return 'review', 'moved_on', (
            f'Claude already moved on from {item_id}' + (f', going with: {went}' if went else '') + '.')
    return 'pending', None, None
