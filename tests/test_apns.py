"""Native app notifications through Apple's push service."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from eponine import main
from eponine.apns import TOKEN_LIFETIME, ApnsSender
from eponine.app import create_app
from eponine.push import Pusher
from eponine.store import Store
from test_server import Clock, World, make_key, question

APPLE_KEY = ec.generate_private_key(ec.SECP256R1())
KEY_PEM = APPLE_KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()).decode()
TOKEN = 'a' * 64


class FakeApple:
    def __init__(self) -> None:
        self.answer: tuple[int, str] = (200, '')
        self.sent: list[dict[str, Any]] = []
        self.badges: list[dict[str, Any]] = []

    def post(self, url: str, headers: dict[str, str], body: bytes) -> tuple[int, str]:
        message = {'url': url, 'headers': headers, 'body': json.loads(body)}
        # Notifications that show something, apart from badge-only updates.
        (self.sent if 'alert' in message['body']['aps'] else self.badges).append(message)
        return self.answer


def sender(apple: FakeApple, clock: Clock | None = None) -> ApnsSender:
    return ApnsSender(KEY_PEM, 'ABC123DEFG', 'DEF123GHIJ', 'com.example.docket', post=apple.post,
                      now=clock or Clock())


def test_a_request_is_what_apple_asks_for() -> None:
    apple = FakeApple()
    assert sender(apple).send(TOKEN, 'production', 'Docket', 'A question waits for you.') == 'sent'
    request = apple.sent[0]
    assert request['url'] == f'https://api.push.apple.com/3/device/{TOKEN}'
    headers = request['headers']
    assert headers['apns-topic'] == 'com.example.docket' and headers['apns-push-type'] == 'alert'
    token = headers['authorization'].removeprefix('bearer ')
    assert jwt.get_unverified_header(token) == {'alg': 'ES256', 'kid': 'ABC123DEFG', 'typ': 'JWT'}
    claims = jwt.decode(token, APPLE_KEY.public_key(), algorithms=['ES256'], options={'verify_iat': False})
    assert claims == {'iss': 'DEF123GHIJ', 'iat': 1_800_000_000}
    assert request['body']['aps']['alert'] == {'title': 'Docket', 'body': 'A question waits for you.'}
    sandbox = sender(apple)
    sandbox.send(TOKEN, 'sandbox', 'Docket', 'x')
    assert apple.sent[-1]['url'].startswith('https://api.sandbox.push.apple.com/3/device/')


def test_the_provider_token_is_reused_then_made_afresh() -> None:
    apple, clock = FakeApple(), Clock()
    apns = sender(apple, clock)
    first = apns.token()
    clock.advance(TOKEN_LIFETIME - 1)
    assert apns.token() == first, 'not more often than every 20 minutes'
    clock.advance(2)
    assert apns.token() != first, 'and well within the hour Apple allows'


@pytest.mark.parametrize(('answer', 'result'), [((410, 'Unregistered'), 'gone'), ((400, 'BadDeviceToken'), 'gone'),
                                                ((400, 'BadTopic'), 'failed'), ((503, 'ServiceUnavailable'), 'failed')])
def test_apples_answers(answer: tuple[int, str], result: str) -> None:
    apple = FakeApple()
    apple.answer = answer
    assert sender(apple).send(TOKEN, 'production', 'Docket', 'x') == result


def test_settings_that_cannot_work_are_refused() -> None:
    for bad in (dict(key_id='short'), dict(team_id='lower12345'), dict(topic='has space'), dict(key='not a key')):
        args = dict(key=KEY_PEM, key_id='ABC123DEFG', team_id='DEF123GHIJ', topic='com.example.docket') | bad
        with pytest.raises(ValueError):
            ApnsSender(post=lambda *a: (200, ''), **args)


@pytest.fixture
def setup(tmp_path) -> Iterator[tuple[World, FakeApple, Store]]:
    apple = FakeApple()
    pusher = Pusher(Store(':memory:'), send=lambda **kwargs: None, apns=sender(apple))
    app = create_app(tmp_path / 'docket.sqlite3', now=Clock(), pusher=pusher)
    store: Store = app.state.store
    barry = store.add_person('barry')
    keys = {'session': make_key(store, barry, 'session', set(), 'desktop'),
            'iphone': make_key(store, barry, 'client', {'see', 'answer'}, 'iPhone app')}
    with TestClient(app) as http:
        yield World(http=http, clock=Clock(), keys=keys), apple, store


def queue_new(world: World, *items: dict) -> None:
    target = world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc-docket', 'session': 's1', 'name': 'bookshelf', 'cwd': 'c', 'root': 'r', 'machine': 'm'}).json()['target']
    world.http.put(f'/v1/targets/{target}/items', headers=world.as_('session'), json={'items': list(items)})


def test_a_registered_app_is_told_of_new_items_without_their_words(setup) -> None:
    world, apple, _ = setup
    registered = world.http.put('/v1/push/apns', headers=world.as_('iphone'),
                                json={'deviceToken': TOKEN.upper(), 'environment': 'sandbox'})
    assert registered.json() == {'subscribed': True, 'showText': False, 'notifyAt': 'medium', 'badge': 'all'}
    queue_new(world, question('q1', 'Tabs or spaces?'))
    assert len(apple.sent) == 1
    assert apple.sent[0]['url'].endswith(f'/3/device/{TOKEN}') and 'sandbox' in apple.sent[0]['url']
    assert apple.sent[0]['body']['aps']['alert']['body'] == 'A question waits for you.'
    assert apple.sent[0]['body']['items'] == ['q1'] and apple.sent[0]['body']['target'], \
        'the ids beside aps, so a tapped notification opens its item'


def test_a_gone_device_is_dropped_and_a_revoked_key_stops_it(setup) -> None:
    world, apple, store = setup
    world.http.put('/v1/push/apns', headers=world.as_('iphone'), json={'deviceToken': TOKEN, 'showText': True})
    apple.answer = (410, 'Unregistered')
    queue_new(world, question('q1'))
    assert store.apns_devices_of(1) == []

    world.http.put('/v1/push/apns', headers=world.as_('iphone'), json={'deviceToken': TOKEN})
    store.revoke_key(next(row['id'] for row in store.keys_of(1) if row['label'] == 'iPhone app'))
    assert store.apns_devices_of(1) == []


def test_a_server_without_an_apple_key_says_so(tmp_path) -> None:
    app = create_app(tmp_path / 'db.sqlite3')
    store: Store = app.state.store
    key = make_key(store, store.add_person('barry'), 'client', {'see'}, 'iPhone app')
    with TestClient(app) as http:
        answer = http.put('/v1/push/apns', headers={'Authorization': f'Bearer {key}'}, json={'deviceToken': TOKEN})
        assert answer.status_code == 404 and 'Apple push key' in answer.json()['detail']
        bad = http.put('/v1/push/apns', headers={'Authorization': f'Bearer {key}'}, json={'deviceToken': 'xyz'})
        assert bad.status_code == 422


def test_serve_wants_all_four_apple_settings(tmp_path, capsys, monkeypatch) -> None:
    monkeypatch.setattr('uvicorn.run', lambda *args, **kwargs: pytest.fail('should not start'))
    for name in ('EPONINE_APNS_KEY_FILE', 'EPONINE_APNS_KEY_ID', 'EPONINE_APNS_TEAM_ID', 'EPONINE_APNS_TOPIC'):
        monkeypatch.delenv(name, raising=False)
    db = str(tmp_path / 'db.sqlite3')
    assert main(['--db', db, 'serve', '--port', '0', '--apns-key-id', 'ABC123DEFG']) == 1
    assert 'missing: key file, team id, topic' in capsys.readouterr().err
    key_file = tmp_path / 'AuthKey.p8'
    key_file.write_text(KEY_PEM, encoding='utf-8')
    assert main(['--db', db, 'serve', '--port', '0', '--apns-key', str(key_file), '--apns-key-id', 'nope',
                 '--apns-team-id', 'DEF123GHIJ', '--apns-topic', 'com.example.docket']) == 1
    assert 'key id' in capsys.readouterr().err


def register_at(world: World, notify_at: str | None = None):  # noqa: F811
    body = {'deviceToken': TOKEN, 'environment': 'sandbox'} | ({} if notify_at is None else {'notifyAt': notify_at})
    return world.http.put('/v1/push/apns', headers=world.as_('iphone'), json=body)


def told(apple: FakeApple) -> list[list[str]]:
    return [one['body']['items'] for one in apple.sent]


def test_a_device_is_told_only_of_items_at_its_threshold(setup) -> None:
    world, apple, _ = setup
    assert register_at(world).json()['notifyAt'] == 'medium', 'medium when not said'
    queue_new(world, question('q1', priority='low'), question('q2'), question('q3', priority='high'),
              question('q4', priority='low', ifUnanswered='blocked'), question('q5', priority='urgent?'))
    assert told(apple) == [['q2', 'q3', 'q4', 'q5']], 'no priority, or an unknown one, counts as medium'


def test_at_blocked_only_blocking_items_notify(setup) -> None:
    world, apple, _ = setup
    register_at(world, 'blocked')
    queue_new(world, question('q1', priority='high'), question('t1', ifUnanswered='blocked'))
    assert told(apple) == [['t1']]


def test_a_device_keeps_its_threshold_when_it_registers_again_without_one(setup) -> None:
    world, apple, store = setup
    assert register_at(world, 'high').json()['notifyAt'] == 'high'
    assert register_at(world).json()['notifyAt'] == 'high', 'a launch does not undo the choice'
    assert register_at(world, 'low').json()['notifyAt'] == 'low'
    assert store.apns_devices_of(1)[0]['notify_at'] == 'low'
    assert register_at(world, 'loud').status_code == 422


def test_an_item_raised_past_the_threshold_notifies_once_then(setup) -> None:
    world, apple, _ = setup
    register_at(world, 'high')
    queue_new(world, question('q1', priority='low'))
    assert told(apple) == []
    queue_new(world, question('q1', priority='high'))
    assert told(apple) == [['q1']], 'raised past it: told now'
    queue_new(world, question('q1', priority='high'), question('q2', priority='low'))
    queue_new(world, question('q1', priority='low', ifUnanswered='blocked'), question('q2', priority='low'))
    assert told(apple) == [['q1']], 'never twice for one item'
    # Gone from the queue and back: a new item, told again.
    queue_new(world, question('q2', priority='low'))
    queue_new(world, question('q1', priority='high'), question('q2', priority='low'))
    assert told(apple) == [['q1'], ['q1']]



def test_a_notification_is_titled_by_what_it_is_about() -> None:
    from eponine.push import what_waits

    question_item = {'id': 'q1', 'kind': 'question', 'title': 'Tabs or spaces?'}
    task_item = {'id': 't1', 'kind': 'task', 'title': 'Merge it'}
    assert what_waits([question_item], 'bookshelf', False, service='Docket')['title'] == 'Docket', \
        "a session's item: its service's name, never Eponine's"
    assert what_waits([question_item], 'bookshelf', False)['body'] == 'A question waits for you.'
    assert what_waits([task_item], 'bookshelf', False)['body'] == 'A task waits for you.'
    assert what_waits([question_item, task_item], 'bookshelf', False)['body'] == '2 things wait for you.'
    asked = what_waits([{'id': 's1', 'title': 'Round prices?'}], 'bookshelf', False, purpose='stakeholder-question')
    assert (asked['title'], asked['body']) == ('Stakeholder question',
                                               'A question about what to build waits for your answer.')
    shown = what_waits([{'id': 's1', 'title': 'Round prices?'}], 'bookshelf', True, purpose='stakeholder-question')
    assert shown['body'] == 'bookshelf: Round prices?'
    assert what_waits([{'id': 's1'}], 'b', False, purpose='stakeholder-answer')['title'] == 'Stakeholder answer'
    assert what_waits([{'id': 's1'}], 'b', False, purpose='stakeholder-draft')['title'] == 'Stakeholder question to send'


def test_a_service_names_itself_when_it_connects_and_its_notifications_carry_that_name(setup) -> None:
    world, apple, store = setup
    world.http.put('/v1/push/apns', headers=world.as_('iphone'), json={'deviceToken': TOKEN})
    queue_new(world, question('q1'))
    assert apple.sent[-1]['body']['aps']['alert']['title'] == 'cc-docket', 'unregistered: its tool id'

    registered = world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc-docket', 'session': 's1', 'name': 'bookshelf', 'cwd': 'c', 'root': 'r', 'machine': 'm',
        'service': {'name': 'Docket'}})
    assert registered.status_code == 200
    world.http.put(f"/v1/targets/{registered.json()['target']}/items", headers=world.as_('session'),
                   json={'items': [question('q1'), question('q2')]})
    assert apple.sent[-1]['body']['aps']['alert'] == {'title': 'Docket', 'body': 'A question waits for you.'}
    # Kept for later connections that don't say it again; another tool is its own service.
    assert store.service_name(1, 'cc-docket') == 'Docket' and store.service_name(1, 'other-tool') == 'other-tool'


def test_one_item_can_be_answered_from_the_notification_several_just_open_the_app(setup) -> None:
    world, apple, _ = setup
    world.http.put('/v1/push/apns', headers=world.as_('iphone'), json={'deviceToken': TOKEN})
    queue_new(world, question('q1'))
    assert apple.sent[-1]['body']['aps']['category'] == 'docket.item'
    assert 'mutable-content' not in apple.sent[-1]['body']['aps'], 'nothing of the item travels in it'
    queue_new(world, question('q1'), question('q2'), question('q3'))
    assert apple.sent[-1]['body']['items'] == ['q2', 'q3'] and 'category' not in apple.sent[-1]['body']['aps']


def badges(apple: FakeApple) -> list[int]:
    return [one['body']['aps']['badge'] for one in apple.badges]


def settle(world: World) -> None:
    """Waits for badge updates made off the request."""
    world.http.app.state.badge_pool.submit(lambda: None).result()  # type: ignore[attr-defined]


def test_the_badge_counts_unanswered_questions_and_tasks(setup) -> None:
    world, apple, _ = setup
    world.http.put('/v1/push/apns', headers=world.as_('iphone'), json={'deviceToken': TOKEN})
    queue_new(world, question('q1'), {**question('t1'), 'kind': 'task'},
              {**question('q2'), 'status': 'assumed'}, question('q3', isDeferred=True))
    assert apple.sent[-1]['body']['aps']['badge'] == 2, 'moved on from, or set aside: not counted'
    target = world.http.get('/v1/targets', headers=world.as_('iphone')).json()['targets'][0]['id']
    # Answered: one fewer, at once, with nothing shown.
    world.http.post(f'/v1/targets/{target}/items/q1/responses', headers=world.as_('iphone'),
                    json={'action': 'answer', 'itemRevision': 1, 'client': 'iPhone', 'choices': ['Tabs']})
    settle(world)
    assert badges(apple)[-1] == 1 and 'alert' not in apple.badges[-1]['body']['aps']
    # Gone from the queue: none left.
    world.http.put(f'/v1/targets/{target}/items', headers=world.as_('session'), json={'items': []})
    assert badges(apple)[-1] == 0


def test_a_device_chooses_what_its_badge_counts_and_a_change_shows_at_once(setup) -> None:
    world, apple, store = setup
    register = lambda **body: world.http.put('/v1/push/apns', headers=world.as_('iphone'),  # noqa: E731
                                             json={'deviceToken': TOKEN, **body})
    queue_new(world, question('q1'), question('q2'), {**question('t1'), 'kind': 'task'})
    assert register().json()['badge'] == 'all'
    assert badges(apple)[-1] == 3, 'registering brings the badge up to date'
    assert register(badge='tasks').json()['badge'] == 'tasks'
    assert badges(apple)[-1] == 1
    assert register().json()['badge'] == 'tasks', 'a launch keeps the choice'
    assert len(apple.badges) == 2, 'unchanged: nothing sent'
    register(badge='questions')
    assert badges(apple)[-1] == 2
    register(badge='off')
    assert badges(apple)[-1] == 0, 'off clears the icon once'
    queue_new(world, question('q1'), question('q2'), question('q4'))
    assert apple.sent[-1]['body']['aps']['badge'] == 0
    assert register(badge='loud').status_code == 422


def test_the_badge_counts_only_sessions_still_running(setup) -> None:
    world, apple, store = setup
    world.http.put('/v1/push/apns', headers=world.as_('iphone'), json={'deviceToken': TOKEN})
    queue_new(world, question('q1'), question('q2'))
    target = store.targets_of(1)[0]['id']
    world.http.post(f'/v1/targets/{target}/end', headers=world.as_('session'))
    settle(world)
    assert badges(apple)[-1] == 0, 'at once, when it ends'
    # Its questions still show, and count again if it is resumed.
    assert len(world.http.get('/v1/targets', headers=world.as_('iphone')).json()['targets'][0]['items']) == 2
    queue_new(world, question('q1'), question('q2'))
    assert badges(apple)[-1] == 2
