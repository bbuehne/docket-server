"""Web notifications: who is told, what they are told, and where it may go."""

from __future__ import annotations

import base64
import json
import os
from typing import Any

import http_ece
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from pywebpush import WebPushException, webpush

from eponine.push import Pusher, is_push_service
from test_server import Clock, World, make_key, question

ENDPOINT = 'https://fcm.googleapis.com/fcm/send/abc123'


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


class Device:
    """A browser's side of a subscription: the keys it would make."""

    def __init__(self) -> None:
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.auth = os.urandom(16)
        public = self.private.public_key().public_bytes(serialization.Encoding.X962,
                                                         serialization.PublicFormat.UncompressedPoint)
        self.keys = {'p256dh': b64(public), 'auth': b64(self.auth)}

    def read(self, body: bytes) -> dict[str, Any]:
        return json.loads(http_ece.decrypt(body, private_key=self.private, auth_secret=self.auth,
                                           version='aes128gcm'))


class FakePushService:
    """Stands where Google's push service would: takes what the real webpush
    posts, encrypted, and answers as the service would."""

    def __init__(self, status: int = 201) -> None:
        self.status = status
        self.posts: list[dict[str, Any]] = []

    def post(self, url: str, data: bytes, headers: dict[str, str], timeout: Any = None) -> Any:
        self.posts.append({'url': url, 'data': data, 'headers': headers})
        service = self

        class Answer:
            status_code = service.status
            reason = 'Created' if service.status < 300 else 'Gone'
            text = ''
            content = b''
            headers: dict[str, str] = {}

        answer = Answer()
        answer.url = url  # type: ignore[attr-defined]
        return answer


@pytest.fixture
def setup(tmp_path):
    service = FakePushService()

    def send(**kwargs: Any) -> Any:
        return webpush(requests_session=service, **kwargs)

    from eponine.app import create_app
    from eponine.store import Store

    clock = Clock()
    pusher = Pusher(Store(':memory:'), send=send)
    app = create_app(tmp_path / 'docket.sqlite3', now=clock, pusher=pusher)
    store: Store = app.state.store
    barry = store.add_person('barry')
    keys = {
        'session': make_key(store, barry, 'session', set(), 'desktop'),
        'phone': make_key(store, barry, 'client', {'see', 'answer'}, 'phone'),
    }
    with TestClient(app) as http:
        yield World(http=http, clock=clock, keys=keys), service, store


def subscribe(world: World, device: Device, show_text: bool = False, endpoint: str = ENDPOINT):
    return world.http.put('/v1/push/subscription', headers=world.as_('phone'),
                          json={'endpoint': endpoint, 'keys': device.keys, 'showText': show_text})


def connect_and_queue(world: World, *items: dict) -> str:
    target = world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc-docket', 'session': 's1', 'name': 'bookshelf', 'cwd': 'c', 'root': 'r', 'machine': 'm'}).json()['target']
    world.http.put(f'/v1/targets/{target}/items', headers=world.as_('session'), json={'items': list(items)})
    return target


def test_a_new_question_reaches_a_subscribed_device_without_its_words(setup) -> None:
    world, service, _ = setup
    device = Device()
    key = world.http.get('/v1/push/key', headers=world.as_('phone')).json()['publicKey']
    assert len(base64.urlsafe_b64decode(key + '==')) == 65, 'an uncompressed P-256 point'
    assert subscribe(world, device).json() == {'subscribed': True, 'showText': False, 'notifyAt': 'medium', 'badge': None}

    connect_and_queue(world, question('q1', 'Tabs or spaces?'))
    assert len(service.posts) == 1
    post = service.posts[0]
    assert post['url'] == ENDPOINT
    assert post['headers']['Authorization'].startswith('vapid t=') and key in post['headers']['Authorization']
    assert b'Tabs' not in post['data'], 'encrypted on the way'
    message = device.read(post['data'])
    assert message == {'title': 'cc-docket', 'body': 'A question waits for you.', 'tag': 'docket',
                       'url': f"/docket#i/{message['target']}/q1",
                       'target': message['target'], 'items': ['q1']}
    assert message['target'], 'names the session, so a tap can open the item'


def test_with_text_turned_on_the_device_is_told_the_question(setup) -> None:
    world, service, _ = setup
    device = Device()
    subscribe(world, device, show_text=True)
    connect_and_queue(world, question('q1', 'Tabs or spaces?'), question('q2', 'Which port?'))
    assert device.read(service.posts[0]['data'])['body'] == 'bookshelf: Tabs or spaces? (and 1 more)'


def test_only_what_is_new_and_open_is_told(setup) -> None:
    world, service, _ = setup
    subscribe(world, Device())
    target = connect_and_queue(world, question('q1'))
    assert len(service.posts) == 1
    world.http.put(f'/v1/targets/{target}/items', headers=world.as_('session'),
                   json={'items': [question('q1', 'Tabs or spaces, reworded?'), question('q2', status='assumed')]})
    assert len(service.posts) == 1, 'a changed item and one Claude moved on from are not news'


def test_a_subscription_ends_with_its_key_or_when_the_service_says_so(setup) -> None:
    world, service, store = setup
    subscribe(world, Device())
    phone = next(row['id'] for row in store.keys_of(1) if row['label'] == 'phone')
    store.revoke_key(phone)
    connect_and_queue(world, question('q1'))
    assert service.posts == []

    world.keys['phone2'] = make_key(store, 1, 'client', {'see', 'answer'}, 'phone 2')
    world.http.put('/v1/push/subscription', headers=world.as_('phone2'),
                   json={'endpoint': ENDPOINT, 'keys': Device().keys})
    service.status = 410
    world.http.put('/v1/targets/' + store.targets_of(1)[0]['id'] + '/items', headers=world.as_('session'),
                   json={'items': [question('q9')]})
    assert store.subscriptions_of(1) == [], 'gone at the push service, gone here'


def test_unsubscribing_stops_notifications(setup) -> None:
    world, service, store = setup
    subscribe(world, Device())
    assert world.http.post('/v1/push/unsubscribe', headers=world.as_('phone'),
                           json={'endpoint': ENDPOINT}).json()['subscribed'] is False
    connect_and_queue(world, question('q1'))
    assert service.posts == []


@pytest.mark.parametrize('endpoint', [
    'http://fcm.googleapis.com/fcm/send/x',          # not encrypted
    'https://169.254.169.254/latest/meta-data',      # the machine's own metadata service
    'https://localhost/x',
    'https://fcm.googleapis.com.evil.example/x',      # a look-alike
    'https://evilfcm.googleapis.com.example/x',
    'https://user@fcm.googleapis.com/x',
    'https://fcm.googleapis.com:8443/x',
])
def test_a_subscription_may_point_only_at_a_browser_push_service(setup, endpoint: str) -> None:
    world, _, _ = setup
    assert not is_push_service(endpoint)
    assert subscribe(world, Device(), endpoint=endpoint).status_code in (400, 422)


def test_the_push_services_browsers_use_are_allowed() -> None:
    for endpoint in ('https://fcm.googleapis.com/fcm/send/x', 'https://updates.push.services.mozilla.com/wpush/v2/x',
                     'https://web.push.apple.com/QGxx', 'https://wns2-par02p.notify.windows.com/w/?token=x'):
        assert is_push_service(endpoint), endpoint


def test_a_push_service_failing_never_reaches_the_session(setup) -> None:
    world, service, _ = setup
    subscribe(world, Device())
    service.status = 500
    target = connect_and_queue(world, question('q1'))
    listed = world.http.get('/v1/targets', headers=world.as_('phone')).json()['targets']
    assert listed[0]['id'] == target and len(listed[0]['items']) == 1
    with pytest.raises(WebPushException):
        raise WebPushException('for coverage of the import', None)


def test_a_browser_is_told_only_of_items_at_its_threshold(setup) -> None:
    world, service, _ = setup
    device = Device()
    answer = world.http.put('/v1/push/subscription', headers=world.as_('phone'),
                            json={'endpoint': ENDPOINT, 'keys': device.keys, 'notifyAt': 'high'})
    assert answer.json()['notifyAt'] == 'high'
    connect_and_queue(world, question('q1'), question('q2', priority='high'))
    [post] = service.posts
    assert device.read(post['data'])['items'] == ['q2']
