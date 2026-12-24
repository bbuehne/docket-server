"""Issue lists: published by one key, read by another, and neither of those
keys able to do or hear anything else."""

from __future__ import annotations

import datetime
import threading
import time
from typing import Any

import httpx2
import pytest

from eponine import main
from eponine.api.issue_lists import MOST_LISTS
from eponine.schema import endpoints
from eponine.store import LIST_FORGOTTEN_AFTER, Store
from test_server import World, connect, make_key, question, send_queue, world  # noqa: F401
from test_streams import Server, server  # noqa: F401

PROJECT = '0f3c2a51-7d1e-4a7e-9a53-5f4f0f0e1c11'
PATH = f'/v1/issue-lists/{PROJECT}'


def at(world: World, later: float = 0) -> str:  # noqa: F811
    moment = datetime.datetime.fromtimestamp(world.clock.at + later, datetime.UTC)
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


def issues(as_of: str, *titles: str, **more: Any) -> dict[str, Any]:
    return {'format': 1, 'name': 'Bookshelf', 'asOf': as_of, 'partial': False,
            'issues': [{'id': f'shelf-{n}', 'title': title, 'state': 'open'} for n, title in enumerate(titles, 1)], **more}


@pytest.fixture
def lists(world: World) -> World:  # noqa: F811
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    world.keys['publisher'] = make_key(store, 1, 'client', {'lists:publish'}, 'Tracker')
    world.keys['reader'] = make_key(store, 1, 'client', {'lists:read'}, 'Editor')
    world.keys['danas publisher'] = make_key(store, 2, 'client', {'lists:publish'}, "Dana's tracker")
    world.keys['danas reader'] = make_key(store, 2, 'client', {'lists:read'}, "Dana's editor")
    return world


def publish(world: World, body: dict[str, Any], who: str = 'publisher', path: str = PATH):  # noqa: F811
    return world.http.put(path, headers=world.as_(who), json=body)


def read(world: World, who: str = 'reader', **headers: str):  # noqa: F811
    return world.http.get(PATH, headers={**world.as_(who), **headers})


def test_a_list_is_published_read_replaced_and_deleted(lists: World) -> None:
    assert read(lists).status_code == 404
    first = issues(at(lists), 'Sort by author', 'Café labels')
    assert publish(lists, first).json() == {'project': PROJECT, 'changed': True}
    assert read(lists).json() == {'project': PROJECT, **first}
    assert lists.http.get('/v1/issue-lists', headers=lists.as_('reader')).json() == {
        'lists': [{'project': PROJECT, 'name': 'Bookshelf', 'asOf': at(lists)}]}

    second = issues(at(lists, 30), 'Sort by author')
    assert publish(lists, second).json()['changed'] is True
    assert read(lists).json()['issues'] == second['issues'], 'the whole list, not added to'

    for _ in range(2):  # The second is a retry of one whose answer was lost.
        gone = lists.http.delete(PATH, headers=lists.as_('publisher'))
        assert gone.status_code == 200 and gone.json() == {'deleted': True}
    assert read(lists).status_code == 404


def test_a_reader_fetches_only_what_is_new(lists: World) -> None:
    publish(lists, issues(at(lists), 'Sort by author'))
    tag = read(lists).headers['etag']
    for known in (tag, f'W/{tag}', f'"other", {tag}'):
        again = read(lists, **{'If-None-Match': known})
        assert again.status_code == 304 and again.content == b'' and again.headers['etag'] == tag, known
    # A refresh that moves only asOf is worth fetching: it says the list still holds.
    assert publish(lists, issues(at(lists, 60), 'Sort by author')).json()['changed'] is False
    fresh = read(lists, **{'If-None-Match': tag})
    assert fresh.status_code == 200 and fresh.json()['asOf'] == at(lists, 60)


def test_an_older_list_or_one_from_the_future_is_refused(lists: World) -> None:
    publish(lists, issues(at(lists), 'Newer'))
    late = publish(lists, issues(at(lists, -1), 'Older'))
    assert late.status_code == 409 and 'newer' in late.json()['detail']
    assert publish(lists, issues(at(lists, 240), 'Clocks differ a little')).status_code == 200
    wrong = publish(lists, issues(at(lists, 3600), 'A wrong clock'))
    assert wrong.status_code == 400 and 'clock' in wrong.json()['detail']
    assert read(lists).json()['issues'][0]['title'] == 'Clocks differ a little'


def test_the_largest_list_allowed_is_taken_and_a_larger_one_refused(lists: World) -> None:
    assert publish(lists, issues(at(lists), *['x' * 150] * 5000)).status_code == 200
    assert len(read(lists).json()['issues']) == 5000
    assert publish(lists, issues(at(lists), *['x'] * 5001)).status_code == 422
    assert publish(lists, issues(at(lists), 'é' * 300)).status_code == 200, 'counted as characters'
    assert publish(lists, issues(at(lists), 'x' * 301)).status_code == 422
    assert publish(lists, issues(at(lists), 'T'), path='/v1/issue-lists/no%20spaces').status_code == 422


def test_each_person_has_their_own_lists_whatever_the_project_is_called(lists: World) -> None:
    connect(lists)
    publish(lists, issues(at(lists), 'Barry\'s'))
    lists.http.post('/v1/shares', headers=lists.as_('phone'), json={
        'machine': 'desktop', 'root': 'C:\\work\\bookshelf', 'person': 'dana', 'canAnswer': True}).raise_for_status()
    assert read(lists, 'danas reader').status_code == 404, 'a share of the project does not carry it'
    lists.http.delete(PATH, headers=lists.as_('danas publisher'))
    publish(lists, issues(at(lists), 'Dana\'s'), 'danas publisher')
    assert read(lists).json()['issues'][0]['title'] == "Barry's"
    assert read(lists, 'danas reader').json()['issues'][0]['title'] == "Dana's"


def test_a_list_nobody_refreshes_is_deleted_and_there_is_a_most(lists: World) -> None:
    store: Store = lists.http.app.state.store  # type: ignore[attr-defined]
    publish(lists, issues(at(lists), 'Forgotten'))
    lists.clock.at += LIST_FORGOTTEN_AFTER - 60
    assert store.forget_issue_lists() == []
    assert read(lists).status_code == 200
    lists.clock.at += 120
    assert [project for _, project in store.forget_issue_lists()] == [PATH.rpartition('/')[2]]
    assert read(lists).status_code == 404

    for n in range(MOST_LISTS):
        assert publish(lists, issues(at(lists)), path=f'/v1/issue-lists/p{n}').status_code == 200
    assert publish(lists, issues(at(lists)), path='/v1/issue-lists/one-more').status_code == 409
    assert publish(lists, issues(at(lists), 'Still taken'), path='/v1/issue-lists/p0').status_code == 200


#: What needs no key, or tells a key only about itself.
OPEN = {'/v1/health', '/v1/me', '/v1/signin', '/v1/signout', '/v1/signin/methods', '/v1/signin/access', '/v1/device',
        '/v1/device/token'}


@pytest.mark.parametrize(('who', 'allowed'), [
    ('publisher', {('PUT', '/v1/issue-lists/{project}'), ('DELETE', '/v1/issue-lists/{project}')}),
    ('reader', {('GET', '/v1/issue-lists/{project}'), ('GET', '/v1/issue-lists'), ('GET', '/v1/events')}),
])
def test_a_key_for_lists_can_make_no_other_call(lists: World, who: str, allowed: set[tuple[str, str]]) -> None:
    send_queue(lists, connect(lists), question())
    refused = 0
    for call in endpoints():
        if call['path'] in OPEN or (call['method'], call['path']) in allowed:
            continue
        path = call['path'].replace('{project}', PROJECT).replace('_id}', '}')
        for name in ('{target}', '{item}', '{response}', '{key}', '{share}', '{team}', '{question}', '{user_code}'):
            path = path.replace(name, '1')
        answer = lists.http.request(call['method'], path, headers=lists.as_(who))
        assert answer.status_code == 403, f'{call["method"]} {path}: {answer.status_code}'
        refused += 1
    assert refused > 30


@pytest.mark.parametrize('who', ['session', 'desktop', 'dashboard'])
def test_no_other_key_reads_or_publishes_lists(lists: World, who: str) -> None:
    publish(lists, issues(at(lists), 'T'))
    assert read(lists, who).status_code == 403
    assert publish(lists, issues(at(lists), 'T'), who).status_code == 403
    assert lists.http.delete(PATH, headers=lists.as_(who)).status_code == 403


def test_a_key_is_for_the_docket_or_for_lists_never_both(lists: World, tmp_path, capsys) -> None:
    for scopes, wanted in ((['lists:read'], 200), (['lists:publish'], 200), (['see', 'lists:read'], 400),
                           (['lists:publish', 'lists:read'], 400), (['answer', 'lists:read'], 400)):
        made = lists.http.post('/v1/keys', headers=lists.as_('phone'), json={
            'label': 'x', 'kind': 'client', 'scopes': scopes})
        assert made.status_code == wanted, scopes
        started = lists.http.post('/v1/device', json={'label': 'x', 'kind': 'client', 'scopes': scopes})
        assert started.status_code == wanted, scopes
    db = str(tmp_path / 'cli.sqlite3')
    assert main(['--db', db, 'person', 'add', 'sam']) == 0
    add = ['--db', db, 'key', 'add', 'sam', '--kind', 'client', '--label', 'Editor', '--scopes']
    assert main([*add, 'lists:read']) == 0
    assert main([*add, 'see,lists:read']) == 1
    assert 'lists:publish or lists:read' in capsys.readouterr().err


def test_a_lists_reader_hears_of_lists_and_nothing_of_the_docket(server: Server) -> None:  # noqa: F811
    for label, scopes in (('publisher', {'lists:publish'}), ('reader', {'lists:read'})):
        server.keys[label] = make_key(server.store, 1, 'client', scopes, label)
    heard: dict[str, list[str]] = {'reader': [], 'phone': []}
    opened = {who: threading.Event() for who in heard}

    def listen(who: str) -> None:
        try:
            with httpx2.stream('GET', server.url + '/v1/events', headers=server.as_(who), timeout=15) as stream:
                for line in stream.iter_lines():
                    heard[who].append(line)
                    opened[who].set()
        except httpx2.HTTPError:
            pass  # Quiet once the test is over: what it heard is checked below.

    for who in heard:
        threading.Thread(target=listen, args=(who,), daemon=True).start()
        assert opened[who].wait(5)

    def body(title: str, second: int) -> dict[str, Any]:
        return issues(f'2026-01-01T00:00:0{second}Z', title)

    target = server.connect()
    server.queue(target, question('q1', 'A private question'))
    server.call('POST', f'/v1/targets/{target}/items/q1/responses', 'phone', json={
        'action': 'answer', 'itemRevision': 1, 'client': 'phone', 'choices': ['Spaces']}).raise_for_status()
    server.call('PUT', PATH, 'publisher', json=body('Sort by author', 1)).raise_for_status()
    server.call('PUT', PATH, 'publisher', json=body('Sort by author', 2)).raise_for_status()  # only asOf: no event
    server.call('PUT', PATH, 'publisher', json=body('Sort by title', 3)).raise_for_status()
    server.call('DELETE', PATH, 'publisher').raise_for_status()
    server.call('POST', f'/v1/targets/{target}/end', 'session').raise_for_status()

    def events(who: str) -> list[str]:
        return [line.removeprefix('event: ') for line in heard[who] if line.startswith('event: ')]

    deadline = time.monotonic() + 5
    while (len(events('reader')) < 4 or events('phone')[-1] != 'target') and time.monotonic() < deadline:
        time.sleep(0.02)
    time.sleep(0.2)
    assert events('reader') == ['hello', 'issue-list', 'issue-list', 'issue-list']
    assert {'target', 'queue', 'response'} <= set(events('phone')) and 'issue-list' not in events('phone')
    said = [line for line in heard['reader'] if line.startswith('data: ')][1:]
    assert set(said) == {f'data: {{"project": "{PROJECT}"}}'}, 'which list, not what is in it'
