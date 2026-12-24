"""What an outside review of the page, sign-in and notifications found, and
what random testing by a client found: each stays mended."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_apns import FakeApple, TOKEN, sender
from test_oidc import come_back, FakeProvider, leave_for_provider, setup  # noqa: F401
from test_server import Clock, make_key, question, send_queue, World, world  # noqa: F401
from test_stakeholders import connect, listed, make_stakeholder, propose, ROOT

from eponine.app import create_app
from eponine.discord import DiscordNotices
from eponine.push import is_push_service, Pusher
from eponine.store import Store


def test_a_sign_in_begun_in_another_browser_signs_nobody_in(setup) -> None:  # noqa: F811
    http, fake, _ = setup
    begun = leave_for_provider(http, fake)
    with TestClient(http.app, base_url='https://docket.example.com') as other:
        back = come_back(other, begun['state'])
        assert back.headers['location'] == '/docket?signin=failed' and 'set-cookie' not in back.headers
        assert other.get('/v1/me').status_code == 401


def test_a_browser_may_begin_to_sign_in_twice(setup) -> None:  # noqa: F811
    http, fake, _ = setup
    first = leave_for_provider(http, fake)
    nonce = fake.nonce
    leave_for_provider(http, fake)
    fake.nonce = nonce
    assert come_back(http, first['state']).headers['location'] == '/docket'


def test_the_owner_accepts_only_the_answer_they_read(world: World) -> None:  # noqa: F811
    target = connect(world)['target']
    make_stakeholder(world)
    path = f"/v1/stakeholder-questions/{propose(world, target).json()['id']}"
    world.http.post(f'{path}/send', headers=world.as_('phone'), json={})
    world.http.post(f'{path}/answer', headers=world.as_('dana'), json={'choice': 'Yes'})
    [read] = listed(world, 'phone')[0]['answers']
    world.http.post(f'{path}/answer', headers=world.as_('dana'), json={'choice': 'No'})
    assert world.http.post(f'{path}/decide', headers=world.as_('phone'), json={'answer': read['id']}).status_code == 404
    [now] = listed(world, 'phone')[0]['answers']
    decided = world.http.post(f'{path}/decide', headers=world.as_('phone'), json={'answer': now['id']}).json()
    assert now['choice'] == 'No' and decided['decision'] == 'No'


def test_an_answer_that_comes_as_the_owner_decides_is_refused(world: World, monkeypatch) -> None:  # noqa: F811
    target = connect(world)['target']
    make_stakeholder(world)
    asked = propose(world, target).json()['id']
    path = f'/v1/stakeholder-questions/{asked}'
    world.http.post(f'{path}/send', headers=world.as_('phone'), json={})
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    real = store.answer_stakeholder_question

    def decided_first(*args: Any) -> int:
        store.decide_stakeholder_question(asked, 'Yes', None, 1)
        return real(*args)

    monkeypatch.setattr(store, 'answer_stakeholder_question', decided_first)
    assert world.http.post(f'{path}/answer', headers=world.as_('dana'), json={'choice': 'No'}).status_code == 409
    assert store.stakeholder_answers(asked) == []


def test_other_peoples_questions_never_crowd_out_a_stakeholders_own(world: World) -> None:  # noqa: F811
    target = connect(world)['target']
    make_stakeholder(world)
    asked = propose(world, target).json()['id']
    world.http.post(f'/v1/stakeholder-questions/{asked}/send', headers=world.as_('phone'), json={})
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    for n in range(501):
        store.add_stakeholder_question(1, 'ELSEWHERE', '/other', target, title=f'{n}', context='', options=[],
                                       recommend=None, addressees=[], state='out')
    assert [one['id'] for one in listed(world, 'dana')] == [asked]


@pytest.fixture
def notified(tmp_path: Path):
    apple, later, told = FakeApple(), [], []
    pusher = Pusher(Store(':memory:'), send=lambda **_: None, apns=sender(apple),
                    later=lambda seconds, do: later.append(do))
    app = create_app(tmp_path / 'n.sqlite3', now=Clock(), pusher=pusher,
                     discord=DiscordNotices(lambda url, body: (told.append(json.dumps(body)), 204)[1]))
    store: Store = app.state.store
    barry, dana = store.add_person('barry'), store.add_person('dana')
    keys = {'session': make_key(store, barry, 'session', set(), 'desktop'),
            'phone': make_key(store, barry, 'client', {'see', 'answer'}, 'phone'),
            'dana': make_key(store, dana, 'client', {'see', 'answer'}, 'dana')}
    with TestClient(app, base_url='http://127.0.0.1:7390') as http:
        here = World(http=http, clock=Clock(), keys=keys)
        http.put('/v1/push/apns', headers=here.as_('dana'), json={'deviceToken': TOKEN})

        def again() -> int:
            """Tries what failed again; how many alerts that sent."""
            apple.answer = (200, '')
            before = len(apple.sent)
            while later:
                later.pop()()
            return sum('alert' in one['body']['aps'] for one in apple.sent[before:])
        yield here, apple, again, told


@pytest.mark.parametrize('meanwhile', ['nothing', 'unshared', 'muted'])
def test_a_notification_is_tried_again_only_for_who_it_still_concerns(notified, meanwhile: str) -> None:
    world, apple, again, _ = notified  # noqa: F811
    target = connect(world)['target']
    share = world.http.post('/v1/shares', headers=world.as_('phone'), json={
        'machine': 'DESKTOP-1', 'root': ROOT, 'person': 'dana', 'canAnswer': True}).json()['id']
    apple.answer = (503, 'ServiceUnavailable')
    send_queue(world, target, question('q1'))
    if meanwhile == 'unshared':
        world.http.post(f'/v1/shares/{share}/remove', headers=world.as_('phone')).raise_for_status()
    elif meanwhile == 'muted':
        world.http.put(f'/v1/targets/{target}/mute', headers=world.as_('dana'), json={'muted': True}).raise_for_status()
    assert again() == (1 if meanwhile == 'nothing' else 0)


@pytest.mark.parametrize('meanwhile', ['nothing', 'withdraw', 'answer', 'unshared'])
def test_a_stakeholder_is_told_again_only_of_what_still_waits_for_them(notified, meanwhile: str) -> None:
    world, apple, again, _ = notified  # noqa: F811
    target = connect(world)['target']
    share = make_stakeholder(world).json()['id']
    path = f"/v1/stakeholder-questions/{propose(world, target).json()['id']}"
    apple.answer = (503, 'ServiceUnavailable')
    world.http.post(f'{path}/send', headers=world.as_('phone'), json={}).raise_for_status()
    if meanwhile == 'withdraw':
        world.http.post(f'{path}/withdraw', headers=world.as_('phone')).raise_for_status()
    elif meanwhile == 'answer':
        world.http.post(f'{path}/answer', headers=world.as_('dana'), json={'choice': 'Yes'}).raise_for_status()
    elif meanwhile == 'unshared':
        world.http.post(f'/v1/shares/{share}/remove', headers=world.as_('phone')).raise_for_status()
    assert again() == (1 if meanwhile == 'nothing' else 0)


def test_a_link_sent_elsewhere_is_to_the_address_the_owner_uses(notified) -> None:
    world, _, _, told = notified  # noqa: F811
    target = connect(world)['target']
    make_stakeholder(world)
    where = world.as_('phone') | {'Host': 'docket.example.com', 'X-Forwarded-Proto': 'https'}
    world.http.put(f'/v1/targets/{target}/stakeholder-settings', headers=where, json={
        'approveEach': False, 'discordWebhook': 'https://discord.com/api/webhooks/123456789012345678/' + 'a' * 68,
    }).raise_for_status()
    # Looked at from the server's own machine since: that address is no use to others.
    world.http.get(f'/v1/targets/{target}/stakeholder-settings', headers=world.as_('phone')).raise_for_status()
    assert propose(world, target).json()['state'] == 'out'
    assert 'https://docket.example.com/docket#s' in told[0] and '127.0.0.1' not in told[0]


@pytest.mark.parametrize('endpoint', ['https://fcm.googleapis.com:99999/x', 'https://fcm.googleapis.com:abc/x', 'https://[x/'])
def test_what_is_no_address_is_no_push_service(endpoint: str) -> None:
    assert not is_push_service(endpoint)


# -- what a client's random testing found --------------------------------------------


def heard(world: World, person: int, monkeypatch) -> list[tuple[str, Any]]:  # noqa: F811
    """What this person's streams are told, from now on."""
    told: list[tuple[str, Any]] = []
    hub = world.http.app.state.hub  # type: ignore[attr-defined]
    real = hub.publish
    monkeypatch.setattr(hub, 'publish', lambda who, event, data: (told.append((event, data)) if who == person else None,
                                                                  real(who, event, data)))
    return told


def answer(world: World, target: str, who: str) -> str:  # noqa: F811
    given = world.http.post(f'/v1/targets/{target}/items/q1/responses', headers=world.as_(who), json={
        'action': 'answer', 'itemRevision': 1, 'client': 'app', 'choices': ['Spaces']})
    given.raise_for_status()
    return given.json()['id']


def test_who_answered_hears_what_became_of_it_after_the_share_ends(world: World, monkeypatch) -> None:  # noqa: F811
    target = connect(world)['target']
    send_queue(world, target, question())
    share = world.http.post('/v1/shares', headers=world.as_('phone'), json={
        'machine': 'DESKTOP-1', 'root': ROOT, 'person': 'dana', 'canAnswer': True}).json()['id']
    given = answer(world, target, 'dana')
    world.http.post(f'/v1/shares/{share}/remove', headers=world.as_('phone')).raise_for_status()
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    told = heard(world, store.person_by_name('dana')['id'], monkeypatch)  # type: ignore[index]
    world.http.post(f'/v1/responses/{given}/resolve', headers=world.as_('phone'), json={'decision': 'dismiss'}).raise_for_status()
    send_queue(world, target, question('q1', 'Something private'))
    assert [(event, data['id'], data['state']) for event, data in told] == [('response', given, 'dismissed')]


def test_clients_hear_that_a_session_that_comes_back_is_offered_what_it_held(world: World, monkeypatch) -> None:  # noqa: F811
    target = connect(world)['target']
    send_queue(world, target, question())
    given = answer(world, target, 'phone')
    responses = f'/v1/targets/{target}/responses'
    world.http.get(responses, params={'wait': 0}, headers=world.as_('session'))
    world.http.post(f'{responses}/{given}/outcome', headers=world.as_('session'),
                    json={'accepted': False, 'waiting': 'trust'}).raise_for_status()
    told = heard(world, 1, monkeypatch)
    connect(world)
    assert [(data['state'], data['waiting']) for event, data in told if event == 'response'] == [('pending', 'trust')]
    [offered] = world.http.get(responses, params={'wait': 0}, headers=world.as_('session')).json()['responses']
    assert offered['id'] == given


def test_a_queue_is_never_told_with_an_older_answer_than_was_told_before(world: World, monkeypatch) -> None:  # noqa: F811
    target = connect(world)['target']
    send_queue(world, target, question())
    given = answer(world, target, 'phone')
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    told = heard(world, 1, monkeypatch)
    real, taking = store.unsettled_response_for, []

    def taken_meanwhile(*args: Any) -> Any:
        found = real(*args)
        if not taking:
            # Read as pending; before that is told, the session takes it.
            taking.append(threading.Thread(target=lambda: world.http.get(
                f'/v1/targets/{target}/responses', params={'wait': 0}, headers=world.as_('session'))))
            taking[0].start()
            taking[0].join(0.5)
        return found

    monkeypatch.setattr(store, 'unsettled_response_for', taken_meanwhile)
    send_queue(world, target, question('q1', ifUnanswered='wait'))
    taking[0].join(5)
    states = [data['items'][0]['response']['state'] if event == 'queue' else data['state'] for event, data in told]
    assert store.response(given)['state'] == 'delivered' and states[-1] == 'delivered', states  # type: ignore[index]


def test_a_share_removed_as_it_is_made_again_is_no_fault_of_the_server(world: World, monkeypatch) -> None:  # noqa: F811
    connect(world)
    share = {'machine': 'DESKTOP-1', 'root': ROOT, 'person': 'dana'}
    world.http.post('/v1/shares', headers=world.as_('phone'), json=share).raise_for_status()
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    real = store.add_share

    def removed_at_once(*args: Any, **how: Any) -> int:
        made = real(*args, **how)
        store.remove_share(made, by=1)
        return made

    with monkeypatch.context() as patched:
        patched.setattr(store, 'add_share', removed_at_once)
        assert world.http.post('/v1/shares', headers=world.as_('phone'), json=share).status_code == 409
    assert world.http.post('/v1/shares', headers=world.as_('phone'), json=share).status_code == 200
