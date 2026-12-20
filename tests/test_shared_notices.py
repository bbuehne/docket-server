"""Notifications for a shared project: who is told of its new items, and a
person's mute for one project shared with them."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from eponine.app import create_app
from eponine.push import Pusher
from eponine.store import Store
from test_apns import FakeApple, sender
from test_server import Clock, World, make_key, question

ROOT = 'C:\\work\\bookshelf'
BARRYS, DANAS = 'a' * 64, 'b' * 64


@pytest.fixture
def setup(tmp_path) -> Iterator[tuple[World, FakeApple]]:
    apple = FakeApple()
    app = create_app(tmp_path / 'e.sqlite3', now=Clock(), pusher=Pusher(Store(':memory:'), send=lambda **_: None,
                                                                         apns=sender(apple)))
    store: Store = app.state.store
    barry, dana = store.add_person('barry'), store.add_person('dana')
    keys = {'session': make_key(store, barry, 'session', set(), 'desktop'),
            'phone': make_key(store, barry, 'client', {'see', 'answer'}, 'phone'),
            'dana': make_key(store, dana, 'client', {'see', 'answer'}, "Dana's phone")}
    with TestClient(app) as http:
        world = World(http=http, clock=Clock(), keys=keys)
        for who, token in (('phone', BARRYS), ('dana', DANAS)):
            http.put('/v1/push/apns', headers=world.as_(who), json={'deviceToken': token})
        yield world, apple


def connect(world: World, session: str = 's1') -> str:
    return world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc-docket', 'session': session, 'name': 'bookshelf', 'cwd': ROOT, 'root': ROOT,
        'project': ROOT, 'machine': 'DESKTOP-1'}).json()['target']


def queue(world: World, target: str, *items: dict) -> None:
    world.http.put(f'/v1/targets/{target}/items', headers=world.as_('session'), json={'items': list(items)})


def share(world: World, **body) -> None:
    assert world.http.post('/v1/shares', headers=world.as_('phone'),
                           json={'machine': 'DESKTOP-1', 'root': ROOT, **body}).status_code == 200


def told(apple: FakeApple) -> list[str]:
    """Whose devices were notified, in order."""
    return ['barry' if one['url'].endswith(BARRYS) else 'dana' for one in apple.sent]


def test_someone_who_may_answer_is_told_and_someone_who_may_only_see_is_not(setup) -> None:
    world, apple = setup
    target = connect(world)
    share(world, person='dana')
    queue(world, target, question('q1'))
    assert told(apple) == ['barry'], 'to see is not to be called on'

    share(world, person='dana', canAnswer=True)
    queue(world, target, question('q1'), question('q2'))
    assert sorted(told(apple)) == ['barry', 'barry', 'dana']
    danas = next(one for one in apple.sent if one['url'].endswith(DANAS))
    assert danas['body']['items'] == ['q2'] and danas['body']['target'] == target


def test_a_person_mutes_one_shared_project_for_every_session_of_it(setup) -> None:
    world, apple = setup
    first = connect(world)
    share(world, person='dana', canAnswer=True)
    seen = world.http.get('/v1/targets', headers=world.as_('dana')).json()['targets'][0]
    assert seen['muted'] is False

    assert world.http.put(f'/v1/targets/{first}/mute', headers=world.as_('dana'),
                          json={'muted': True}).json() == {'muted': True}
    assert world.http.get('/v1/targets', headers=world.as_('dana')).json()['targets'][0]['muted'] is True
    # A session of the same project that starts later is muted too.
    later = connect(world, 's2')
    queue(world, first, question('q1'))
    queue(world, later, question('q2'))
    assert told(apple) == ['barry', 'barry'], 'muted: the items show, but notify none of her devices'
    assert len(world.http.get('/v1/targets', headers=world.as_('dana')).json()['targets']) == 2

    world.http.put(f'/v1/targets/{later}/mute', headers=world.as_('dana'), json={'muted': False})
    queue(world, first, question('q1'), question('q3'))
    assert told(apple)[-2:] in (['barry', 'dana'], ['dana', 'barry'])


def test_only_a_shared_project_can_be_muted(setup) -> None:
    world, _ = setup
    target = connect(world)
    own = world.http.put(f'/v1/targets/{target}/mute', headers=world.as_('phone'), json={'muted': True})
    assert own.status_code == 400 and 'your own project' in own.json()['detail']
    assert world.http.get('/v1/targets', headers=world.as_('phone')).json()['targets'][0]['muted'] is None
    # Not shared with her at all: it answers as missing.
    assert world.http.put(f'/v1/targets/{target}/mute', headers=world.as_('dana'),
                          json={'muted': True}).status_code == 404
