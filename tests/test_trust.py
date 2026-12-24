"""Trusting a device without spending an answer on it: a session lists the
devices that may answer it, hears when that list changes, and may hold an
answer from a device it doesn't trust yet instead of refusing it."""

from __future__ import annotations

import threading
import time

from eponine.api.sessions import REDELIVER_AFTER
from eponine.signing import fingerprint_of
from test_server import World, connect, outcome, poll, question, respond, send_queue, world  # noqa: F401
from test_signing import SigningDevice, register


def devices(world: World) -> list[dict]:  # noqa: F811
    answer = world.http.get('/v1/devices', headers=world.as_('session'))
    assert answer.status_code == 200, answer.text
    return answer.json()['devices']


def devices_at(world: World, target: str) -> float | None:  # noqa: F811
    answer = world.http.get(f'/v1/targets/{target}/responses', params={'wait': 0}, headers=world.as_('session'))
    return answer.json()['devicesAt']


def test_a_session_lists_the_devices_that_may_answer_it(world: World) -> None:  # noqa: F811
    target = connect(world)
    assert devices(world) == [] and devices_at(world, target) is None
    phone = SigningDevice()
    register(world, phone)
    [listed] = devices(world)
    assert listed == {'fingerprint': fingerprint_of(phone.public), 'signerKey': phone.public, 'person': 'barry',
                      'label': 'phone', 'registeredAt': listed['registeredAt']}
    seen = devices_at(world, target)
    assert seen == listed['registeredAt']

    # Dana's device is not Barry's business until a share lets her answer.
    world.clock.advance(5)
    register(world, SigningDevice(), 'dana')
    assert [one['person'] for one in devices(world)] == ['barry']
    world.clock.advance(5)
    world.http.post('/v1/shares', headers=world.as_('phone'),
                    json={'machine': 'desktop', 'root': 'C:\\work\\bookshelf', 'person': 'dana'})
    assert [one['person'] for one in devices(world)] == ['barry'], 'to see is not to answer'
    world.http.post('/v1/shares', headers=world.as_('phone'),
                    json={'machine': 'desktop', 'root': 'C:\\work\\bookshelf', 'person': 'dana', 'canAnswer': True})
    assert sorted(one['person'] for one in devices(world)) == ['barry', 'dana']
    assert devices_at(world, target) > seen, 'a new answerer is news'

    # A revoked key's device goes, and that is news too.
    seen = devices_at(world, target)
    world.clock.advance(5)
    phone_key = next(row['id'] for row in world.http.get('/v1/keys', headers=world.as_('phone')).json()['keys']
                     if row['label'] == 'phone')
    assert world.http.post(f'/v1/keys/{phone_key}/revoke', headers=world.as_('desktop')).status_code == 200
    assert [one['person'] for one in devices(world)] == ['dana']
    assert devices_at(world, target) > seen


def test_the_list_is_for_sessions_only(world: World) -> None:  # noqa: F811
    assert world.http.get('/v1/devices', headers=world.as_('phone')).status_code == 403


def test_connecting_says_when_the_devices_last_changed(world: World) -> None:  # noqa: F811
    register(world, SigningDevice())
    answer = world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc-docket', 'session': 's9', 'name': 'b', 'cwd': 'c', 'root': 'r', 'machine': 'm'}).json()
    assert answer['devicesAt'] == devices(world)[0]['registeredAt']


def test_a_new_device_wakes_a_waiting_session(world: World) -> None:  # noqa: F811
    target = connect(world)
    result: dict = {}

    def wait() -> None:
        began = time.monotonic()
        answer = world.http.get(f'/v1/targets/{target}/responses', params={'wait': 20}, headers=world.as_('session'))
        result.update(answer.json(), seconds=time.monotonic() - began)

    waiting = threading.Thread(target=wait)
    waiting.start()
    time.sleep(0.5)
    register(world, SigningDevice())
    waiting.join(timeout=10)
    assert result['seconds'] < 5, 'woken, not timed out'
    assert result['responses'] == [] and result['devicesAt'] is not None


def test_an_answer_held_for_trust_stays_open_and_comes_back_on_reconnect(world: World) -> None:  # noqa: F811
    target = connect(world)
    send_queue(world, target, question())
    sent = respond(world, target).json()
    [given] = poll(world, target)
    held = outcome(world, target, given['id'], False, waiting='trust',
                   reason='Waiting for you to trust this device in Claude Code.')
    assert held.json() == {'state': 'delivered'}
    seen = world.http.get('/v1/targets', headers=world.as_('phone')).json()['targets'][0]['items'][0]['response']
    assert (seen['id'], seen['state'], seen['waiting']) == (sent['id'], 'delivered', 'trust')
    assert seen['reason'] == 'Waiting for you to trust this device in Claude Code.'
    second = respond(world, target).json()
    assert (second['state'], second['conflict']) == ('review', 'pending'), 'one answer at a time'

    # Not offered again on the timer: the session has it.
    world.clock.advance(REDELIVER_AFTER * 3)
    assert poll(world, target) == []
    # But a session that starts again may have lost it: offered again.
    assert connect(world) == target
    [again] = poll(world, target)
    assert again['id'] == sent['id'] and again['waiting'] == 'trust'

    # Trusted: the real outcome settles it.
    assert outcome(world, target, sent['id'], True, outcome='answered').json() == {'state': 'accepted'}
    settled = world.http.get('/v1/targets', headers=world.as_('phone')).json()['targets'][0]['items'][0]['response']
    assert settled is None or settled['waiting'] is None


def test_an_answer_held_for_trust_can_be_withdrawn(world: World) -> None:  # noqa: F811
    target = connect(world)
    send_queue(world, target, question())
    sent = respond(world, target).json()
    poll(world, target)
    outcome(world, target, sent['id'], False, waiting='trust')
    withdrawn = world.http.post(f"/v1/responses/{sent['id']}/resolve", headers=world.as_('phone'),
                                json={'decision': 'dismiss'})
    assert withdrawn.status_code == 200 and withdrawn.json()['state'] == 'dismissed'
    # The session's later word doesn't bring it back.
    assert outcome(world, target, sent['id'], True).json() == {'state': 'dismissed'}
    assert connect(world) == target and poll(world, target) == []
    # A plain delivered answer still can't be taken back.
    send_queue(world, target, question('q2'))
    other = respond(world, target, 'q2').json()
    poll(world, target)
    assert world.http.post(f"/v1/responses/{other['id']}/resolve", headers=world.as_('phone'),
                           json={'decision': 'dismiss'}).status_code == 409


def test_waiting_and_accepted_dont_mix(world: World) -> None:  # noqa: F811
    target = connect(world)
    send_queue(world, target, question())
    respond(world, target)
    [given] = poll(world, target)
    assert outcome(world, target, given['id'], True, waiting='trust').status_code == 422


def test_a_session_checks_before_applying_and_settling_first_wins(world: World) -> None:  # noqa: F811
    target = connect(world)
    send_queue(world, target, question())
    sent = respond(world, target).json()
    poll(world, target)
    assert outcome(world, target, sent['id'], False, waiting='trust').json() == {'state': 'delivered'}
    # Asking again is how a session checks it's still wanted: it still is.
    assert outcome(world, target, sent['id'], False, waiting='trust').json() == {'state': 'delivered'}
    # The session settles it first: then it is too late to withdraw.
    assert outcome(world, target, sent['id'], True).json() == {'state': 'accepted'}
    late = world.http.post(f"/v1/responses/{sent['id']}/resolve", headers=world.as_('phone'),
                           json={'decision': 'dismiss'})
    assert late.status_code == 409 and 'accepted' in late.json()['detail']

    # Withdrawn first: asking again says so, and nothing later changes it.
    send_queue(world, target, question('q2'))
    other = respond(world, target, 'q2').json()
    poll(world, target)
    outcome(world, target, other['id'], False, waiting='trust')
    world.http.post(f"/v1/responses/{other['id']}/resolve", headers=world.as_('phone'), json={'decision': 'dismiss'})
    assert outcome(world, target, other['id'], False, waiting='trust').json() == {'state': 'dismissed'}


def test_of_two_settlements_only_the_first_wins(world: World) -> None:  # noqa: F811
    store = world.http.app.state.store  # type: ignore[attr-defined]
    target = connect(world)
    send_queue(world, target, question())
    sent = respond(world, target).json()
    poll(world, target)
    assert store.settle(sent['id'], 'accepted', only_from=('pending', 'delivered')) is True
    assert store.settle(sent['id'], 'dismissed', only_from=('delivered',)) is False
    assert store.response(sent['id'])['state'] == 'accepted'


def test_sharing_differently_and_teams_move_devices_at(world: World) -> None:  # noqa: F811
    """A session asks for the devices again only when `devicesAt` has moved."""
    store = world.http.app.state.store  # type: ignore[attr-defined]
    target = connect(world)
    dana, barry = (store.person_by_name(name)['id'] for name in ('dana', 'barry'))
    team = store.add_team('lighting')
    store.set_member(team, barry, True)
    root = {'machine': 'desktop', 'root': 'C:\\work\\bookshelf'}

    def share(**body: object) -> int:
        answer = world.http.post('/v1/shares', headers=world.as_('phone'), json={**root, **body})
        assert answer.status_code == 200, answer.text
        return answer.json()['id']

    shared = share(person='dana')
    share(team=team, canAnswer=True)
    steps = [lambda: share(person='dana', canAnswer=True), lambda: share(person='dana'),
             lambda: store.set_member(team, dana, False), lambda: store.remove_member(team, dana),
             lambda: (share(person='dana', canAnswer=True), world.clock.advance(5),
                      world.http.post(f'/v1/shares/{shared}/remove', headers=world.as_('phone')))]
    before = devices_at(world, target)
    for step in steps:
        world.clock.advance(10)
        step()
        after = devices_at(world, target)
        assert after == world.clock.at and after != before
        before = after
