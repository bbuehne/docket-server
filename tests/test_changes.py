"""Changing a decision, leaving a question unanswered, and answers signed for
one session only."""

from __future__ import annotations

import json
import secrets

import pytest

from eponine.models import QueueIn
from eponine.push import Pusher
from eponine.signing import asked_digest, fingerprint_of, signed_text, verifies
from eponine.store import VANISHED_AFTER
from test_server import World, outcome, overhear, poll, question, respond, world  # noqa: F401
from test_signing import SigningDevice, register

ROOT = 'C:\\work\\bookshelf'
ORIGIN = 'the-sessions-own-id-0001'


def connect(world: World, session: str = 'session-1', **more: object) -> str:  # noqa: F811
    answer = world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc-docket', 'session': session, 'name': 'bookshelf', 'cwd': ROOT, 'root': ROOT, 'repoRoot': ROOT,
        'machine': 'DESKTOP-1', 'actions': ['change', 'decline'], 'origin': ORIGIN, **more})
    assert answer.status_code == 200, answer.text
    return answer.json()['target']


def decision(item_id: str = 'q1', choice: str | None = 'Tabs', **more: object) -> dict:
    said = {'how': 'dismissed'} if choice is None else {'how': 'answered', 'answer': {'choices': [choice], 'text': ''}}
    return {'id': item_id, 'kind': 'question', 'title': 'Tabs or spaces?', 'decidedAt': 1_800_000_000.0,
            'content': {'context': '', 'options': ['Tabs', 'Spaces'], 'isMulti': False, **said}, **more}


def send(world: World, target: str, *items: dict, decided: tuple[dict, ...] = ()) -> dict:  # noqa: F811
    answer = world.http.put(f'/v1/targets/{target}/items', headers=world.as_('session'),
                            json={'items': list(items), 'decided': list(decided)})
    assert answer.status_code == 200, answer.text
    return answer.json()


def seen(world: World, who: str = 'phone') -> dict:  # noqa: F811
    return world.http.get('/v1/targets', headers=world.as_(who)).json()['targets'][0]


def change(world: World, target: str, who: str = 'phone', **more: object):  # noqa: F811
    return respond(world, target, who=who, action='change', **more)


def share(world: World, **body: object) -> None:  # noqa: F811
    given = world.http.post('/v1/shares', headers=world.as_('phone'),
                            json={'machine': 'DESKTOP-1', 'root': ROOT, 'person': 'dana', 'canAnswer': True, **body})
    assert given.status_code == 200, given.text


def answered_by_dana(world: World) -> tuple[str, str]:  # noqa: F811
    """A project shared with dana, whose answer to q1 the session applied, and
    an answer to q2 the owner gave."""
    target = connect(world)
    share(world, straightThrough=True)
    send(world, target, question(), question('q2'))
    given = respond(world, target, who='dana', choices=['Tabs']).json()['id']
    poll(world, target)
    outcome(world, target, given, True)
    send(world, target, decided=(decision('q2', 'Spaces'), decision(fromResponse=given)))
    return target, given


# -- the owner --------------------------------------------------------------------------


def test_an_answer_can_be_changed_and_the_list_then_says_the_new_one(world: World) -> None:  # noqa: F811
    target = connect(world)
    taken = send(world, target, decided=(decision(),))
    assert taken == {'items': [], 'decided': [{'id': 'q1', 'revision': 1}]}
    one = seen(world)
    assert one['actions'] == ['change', 'decline'] and one['origin'] == ORIGIN
    assert one['decided'][0]['content']['answer'] == {'choices': ['Tabs'], 'text': ''}
    assert one['decided'][0]['person'] is None and one['decided'][0]['response'] is None

    sent = change(world, target)
    assert sent.status_code == 200, sent.text
    assert sent.json()['state'] == 'pending' and sent.json()['title'] == 'Tabs or spaces?'
    assert seen(world)['decided'][0]['response']['action'] == 'change', 'a client sees it on its way'
    second = change(world, target, who='desktop').json()
    assert (second['state'], second['conflict']) == ('review', 'pending')

    given = poll(world, target)
    assert [(one['action'], one['item'], one['body']['choices']) for one in given] == [('change', 'q1', ['Spaces'])]
    outcome(world, target, given[0]['id'], True)
    assert send(world, target, decided=(decision(choice='Spaces'),))['decided'] == [{'id': 'q1', 'revision': 2}]


def test_a_change_needs_a_choice_or_some_words(world: World) -> None:  # noqa: F811
    target = connect(world)
    send(world, target, decided=(decision(),))
    assert change(world, target, choices=[]).status_code == 400
    assert change(world, target, choices=[], text='Neither.').status_code == 200


def test_a_change_to_an_answer_that_changed_is_held_then_goes_as_a_change(world: World) -> None:  # noqa: F811
    target = connect(world)
    send(world, target, decided=(decision(),))
    send(world, target, decided=(decision(choice=None),))
    held = change(world, target).json()
    assert (held['state'], held['conflict']) == ('review', 'changed')
    assert poll(world, target) == []
    assert world.http.post(f'/v1/responses/{held["id"]}/resolve', headers=world.as_('phone'),
                           json={'decision': 'send'}).status_code == 200
    given = poll(world, target)[0]
    assert (given['action'], given['itemRevision'], given['asCorrection']) == ('change', 2, True)


def test_a_change_the_session_refused_can_be_tried_again_as_one(world: World) -> None:  # noqa: F811
    target = connect(world)
    send(world, target, decided=(decision(),))
    first = change(world, target).json()['id']
    poll(world, target)
    outcome(world, target, first, False, reason='Claude could not be told.')
    world.http.post(f'/v1/responses/{first}/resolve', headers=world.as_('phone'), json={'decision': 'send'})
    assert poll(world, target)[0]['action'] == 'change'


def test_a_change_to_a_decision_no_longer_kept_can_only_go_as_words(world: World) -> None:  # noqa: F811
    target = connect(world)
    send(world, target, decided=(decision(),))
    send(world, target)
    held = change(world, target).json()
    assert (held['state'], held['conflict']) == ('review', 'gone')
    world.http.post(f'/v1/responses/{held["id"]}/resolve', headers=world.as_('phone'), json={'decision': 'send'})
    assert poll(world, target)[0]['action'] == 'followup'


def test_a_decision_that_comes_back_counts_on(world: World) -> None:  # noqa: F811
    target = connect(world)
    send(world, target, decided=(decision(),))
    send(world, target)
    assert send(world, target, decided=(decision(choice='Spaces'),))['decided'] == [{'id': 'q1', 'revision': 2}]


def test_a_question_can_be_left_unanswered(world: World) -> None:  # noqa: F811
    target = connect(world)
    send(world, target, question(), question('q2', status='assumed'))
    assert respond(world, target, item='q2', action='decline', choices=[]).status_code == 400, 'that is what keep is for'
    sent = respond(world, target, action='decline', choices=[])
    assert sent.status_code == 200 and sent.json()['state'] == 'pending'
    assert poll(world, target)[0]['action'] == 'decline'


def test_declining_a_question_that_is_gone_is_not_sent_on(world: World) -> None:  # noqa: F811
    target = connect(world)
    send(world, target, question())
    send(world, target, question(title='Reworded'))
    held = respond(world, target, action='decline', choices=[]).json()
    assert held['conflict'] == 'changed'
    send(world, target)
    sent = world.http.post(f'/v1/responses/{held["id"]}/resolve', headers=world.as_('phone'), json={'decision': 'send'})
    assert sent.status_code == 409


def test_a_session_that_did_not_say_so_is_sent_neither(world: World) -> None:  # noqa: F811
    target = connect(world, actions=[])
    send(world, target, question())
    assert seen(world)['actions'] == []
    for action in ('decline', 'change'):
        refused = respond(world, target, action=action)
        assert refused.status_code == 409 and 'needs an update' in refused.json()['detail']
    # An action from a later version is no reason to refuse the session.
    connect(world, actions=['decline', 'rewind'])
    assert seen(world)['actions'] == ['decline']


# -- whose they are -----------------------------------------------------------------------


def test_someone_else_sees_only_their_own_answer_and_a_change_waits_for_the_owner(world: World) -> None:  # noqa: F811
    target, _ = answered_by_dana(world)
    assert [one['id'] for one in seen(world)['decided']] == ['q2', 'q1']
    assert seen(world)['decided'][1]['person'] == 'dana'
    hers = seen(world, 'dana')
    assert [one['id'] for one in hers['decided']] == ['q1'] and hers['actions'] == ['change']

    assert change(world, target, who='dana', item='q2').status_code == 403
    sent = change(world, target, who='dana').json()
    assert (sent['state'], sent['conflict']) == ('review', 'shared'), 'also where the share lets answers through'
    assert 'dana changed their answer' in sent['reason']
    assert poll(world, target) == []
    resolve = f'/v1/responses/{sent["id"]}/resolve'
    assert world.http.post(resolve, headers=world.as_('dana'), json={'decision': 'send'}).status_code == 403
    assert world.http.post(resolve, headers=world.as_('phone'), json={'decision': 'send'}).status_code == 200
    given = poll(world, target)[0]
    assert given['action'] == 'change' and given['person'] == 'dana'


def test_someone_else_cannot_send_on_their_change_that_was_held_as_stale(world: World) -> None:  # noqa: F811
    target, given = answered_by_dana(world)
    send(world, target, decided=(decision(choice='Neither', fromResponse=given),))
    held = change(world, target, who='dana').json()
    assert held['conflict'] == 'changed'
    assert world.http.post(f'/v1/responses/{held["id"]}/resolve', headers=world.as_('dana'),
                           json={'decision': 'send'}).status_code == 403


def test_once_the_owner_decides_it_anew_it_is_no_longer_theirs(world: World) -> None:  # noqa: F811
    target, _ = answered_by_dana(world)
    send(world, target, decided=(decision(choice='Spaces'),))
    assert seen(world, 'dana')['decided'] == []
    assert change(world, target, who='dana').status_code == 403


def test_someone_who_may_only_look_sees_no_decisions(world: World) -> None:  # noqa: F811
    target, _ = answered_by_dana(world)
    share(world, canAnswer=False)
    hers = seen(world, 'dana')
    assert hers['decided'] == [] and hers['actions'] == []
    assert change(world, target, who='dana').status_code == 403


def test_someone_else_cannot_leave_a_question_unanswered(world: World) -> None:  # noqa: F811
    target = connect(world)
    share(world, straightThrough=True)
    send(world, target, question())
    assert respond(world, target, who='dana', action='decline', choices=[]).status_code == 403


def test_the_stream_tells_no_one_else_of_the_owners_decisions(world: World) -> None:  # noqa: F811
    target = connect(world)
    share(world)
    hers = overhear(world, 2)
    send(world, target, question('q9'), decided=(decision(choice='PRIVATE-WORDS'),))
    change(world, target, choices=[], text='MORE-PRIVATE-WORDS')
    assert any('q9' in one for one in hers), 'she hears of the queue'
    assert not any('PRIVATE-WORDS' in one for one in hers)


# -- how long they are kept --------------------------------------------------------------


def test_a_decisions_words_go_when_its_session_ends(world: World) -> None:  # noqa: F811
    target = connect(world)
    send(world, target, decided=(decision(choice='PRIVATE-WORDS'),))
    heard = overhear(world, 1)
    world.http.post(f'/v1/targets/{target}/end', headers=world.as_('session'))
    assert seen(world)['decided'] == []
    assert any('"decided":[]' in one.replace(' ', '') for one in heard if one.startswith('event: queue'))
    store = world.http.app.state.store  # type: ignore[attr-defined]
    assert store._one("SELECT 1 FROM decided WHERE body LIKE '%PRIVATE-WORDS%'") is None


def test_they_go_too_when_a_session_was_not_heard_from(world: World) -> None:  # noqa: F811
    target = connect(world)
    send(world, target, decided=(decision(),))
    world.clock.advance(VANISHED_AFTER + 1)
    store = world.http.app.state.store  # type: ignore[attr-defined]
    store.purge()
    assert store.decided_of(target) == []


def test_decisions_neither_count_nor_notify_and_a_question_left_unanswered_stops_counting(
        world: World, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    told: list[list[str]] = []
    monkeypatch.setattr(Pusher, 'notify', lambda _self, _who, items, *_rest: told.append([one['id'] for one in items]))
    store = world.http.app.state.store  # type: ignore[attr-defined]
    target = connect(world)
    send(world, target, question('q9'), decided=(decision(),))
    assert told == [['q9']] and sum(store.unanswered(1).values()) == 1
    respond(world, target, item='q9', action='decline', choices=[])
    assert sum(store.unanswered(1).values()) == 0


def test_each_decision_is_listed_once() -> None:
    with pytest.raises(ValueError, match='listed twice'):
        QueueIn.model_validate({'items': [], 'decided': [decision(), decision()]})


# -- signed for one session ---------------------------------------------------------------


def signed(device: SigningDevice, target: str, item: dict, **fields: object) -> dict:
    return device.response(target, 'q1', asked=asked_digest(item), **fields)


def test_a_change_is_signed_over_the_answer_it_replaces_and_the_sessions_own_id(world: World) -> None:  # noqa: F811
    device = SigningDevice()
    register(world, device)
    target = connect(world)
    send(world, target, decided=(decision(),))
    url = f'/v1/targets/{target}/items/q1/responses'
    other = signed(device, target, decision(choice='Spaces'), action='change', origin=ORIGIN)
    assert world.http.post(url, headers=world.as_('phone'), json=other).status_code == 409, 'it showed another answer'
    body = signed(device, target, decision(), action='change', origin=ORIGIN)
    sent = world.http.post(url, headers=world.as_('phone'), json=body)
    assert sent.status_code == 200, sent.text
    given = poll(world, target)[0]
    said = json.loads(given['signed'])
    assert said['origin'] == ORIGIN and said['action'] == 'change' and said['asked'] == asked_digest(decision())
    assert verifies(device.public, given['signed'], given['signature']['value'])
    assert 'origin' not in given['body']


def test_an_answer_signed_for_another_session_is_refused(world: World) -> None:  # noqa: F811
    device = SigningDevice()
    register(world, device)
    target = connect(world)
    send(world, target, question())
    url = f'/v1/targets/{target}/items/q1/responses'
    elsewhere = signed(device, target, question(), origin='another-sessions-id-0002')
    assert world.http.post(url, headers=world.as_('phone'), json=elsewhere).status_code == 409
    older = signed(device, target, question())
    assert world.http.post(url, headers=world.as_('phone'), json=older).status_code == 200, 'an older app signs none'


def test_a_held_change_sent_on_is_signed_as_a_change(world: World) -> None:  # noqa: F811
    device = SigningDevice()
    register(world, device)
    target = connect(world)
    send(world, target, decided=(decision(),))
    now = decision(choice='Neither')
    send(world, target, decided=(now,))
    held = world.http.post(f'/v1/targets/{target}/items/q1/responses', headers=world.as_('phone'),
                           json=signed(device, target, decision(), action='change', origin=ORIGIN)).json()
    assert held['conflict'] == 'changed'

    def sent_on(**fields: object) -> dict:
        over = {'action': 'change', 'itemRevision': 2, 'client': 'phone', 'choices': ['Spaces'], 'text': '',
                'isDone': None, 'isDeferred': None, 'group': None, 'asCorrection': True, 'sentAt': 1_800_000_100.25,
                'nonce': secrets.token_urlsafe(18), 'asked': asked_digest(now), 'origin': ORIGIN, **fields}
        return {'decision': 'send', 'sentAt': over['sentAt'], 'nonce': over['nonce'], 'asked': over['asked'],
                'origin': over['origin'], 'signature': {'key': fingerprint_of(device.public),
                                                        'value': device.sign(signed_text(target, 'q1', over))}}
    url = f'/v1/responses/{held["id"]}/resolve'
    old = world.http.post(url, headers=world.as_('phone'), json=sent_on(action='followup', asked=None, origin=None))
    assert old.status_code == 409 and 'update the app' in old.json()['detail'], 'an app that thinks it is a follow-up'
    assert world.http.post(url, headers=world.as_('phone'), json=sent_on()).status_code == 200
    given = poll(world, target)[0]
    assert given['action'] == 'change' and json.loads(given['signed'])['itemRevision'] == 2
