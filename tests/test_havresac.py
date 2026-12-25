"""Havresac with a real Eponine beside it: files put in, seen by those who may,
and gone when they are no longer needed."""

from __future__ import annotations

import ast
import secrets
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient

from eponine.api.files import FIRST_ASKED, Files, make_ticket
from eponine.app import create_app as eponine_app
from eponine.havresac import digest, main
from eponine.havresac.app import create_app
from eponine.havresac.config import BadSettings, parse
from eponine.havresac.issuer import Issuer, Unreachable
from eponine.havresac.shelf import DAY, Shelf
from eponine.havresac.types import FAMILIES, endings, looks_like
from eponine.push import Pusher
from eponine.store import Store

ADDRESS = 'https://files.example.com'
SETTINGS = f'[server]\naddress = "{ADDRESS}"\n[sizes]\nattached_file_mb = 9\nleave_free_gb = 0\n'
PNG = b'\x89PNG\r\n\x1a\n' + b'picture' * 40
MP3 = b'ID3' + bytes(range(256)) * 4


class Through(httpx2.BaseTransport):
    """Calls the other app as if over the network; `is_down`: nobody answers."""

    def __init__(self, http: Any = None) -> None:
        self.http = http
        self.is_down = False

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        if self.is_down:
            raise httpx2.ConnectError('nobody there')
        headers = {name: value for name, value in request.headers.items() if name not in ('host', 'content-length')}
        answer = self.http.request(request.method, str(request.url.raw_path, 'ascii'), content=request.read(), headers=headers)
        return httpx2.Response(answer.status_code, headers={'content-type': answer.headers.get('content-type', '')},
                               content=answer.content)


class Told(Pusher):
    """Keeps what people were told; `takes`: whether a device took it."""

    def __init__(self) -> None:
        super().__init__(Store(':memory:'))
        self.said: list[tuple[int, str]] = []
        self.takes = 1

    def notify(self, person_id: int, items: Any, *rest: Any, **more: Any) -> int:
        self.said += [(person_id, item['title']) for item in items]
        return self.takes


@dataclass
class World:
    eponine: Any
    havresac: Any
    shelf: Shelf
    store: Store
    to_eponine: Through
    files: Files
    push: Told
    folder: Path
    at: list[float]
    people: dict[str, int] = field(default_factory=dict)

    def key(self, person: str, kind: str = 'session') -> dict[str, str]:
        if person not in self.people:
            self.people[person] = self.store.add_person(person)
        secret = secrets.token_urlsafe(16)
        self.store.add_key(self.people[person], 'a tool', kind, {'see', 'answer'} if kind == 'client' else set(), secret)
        return {'Authorization': f'Bearer {secret}'}

    def ask(self, key: dict[str, str], bundle: str, **more: Any) -> str:
        """A question with files, in a session."""
        target = self.eponine.post('/v1/targets', headers=key, json={
            'tool': 'cc-docket', 'session': 's', 'name': 'n', 'cwd': 'c', 'root': 'r', 'machine': 'm'}).json()['target']
        self.queue(key, target, bundle)
        return target

    def queue(self, key: dict[str, str], target: str, bundle: str | None) -> None:
        items = [] if bundle is None else [{'id': 'q1', 'kind': 'question', 'title': 'Which?', 'status': 'open', 'meta': {}, 'content': {
            'files': {'bundle': bundle, 'digest': digest.METHOD, 'items': []}}}]
        self.eponine.put(f'/v1/targets/{target}/items', headers=key, json={'items': items}).raise_for_status()

    def ticket(self, key: dict[str, str], target: str) -> Any:
        return self.eponine.post('/v1/files/tickets', headers=key, json={'target': target, 'item': 'q1'})

    def later(self, days: float) -> None:
        self.at[0] += days * DAY

    def tend(self) -> None:
        self.havresac.app.state.tend()

    def on_disk(self) -> list[str]:
        return sorted(path.relative_to(self.folder / 'files').as_posix() for path in (self.folder / 'files').rglob('*') if path.is_file())


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    # An answer is otherwise kept a minute, which a test would have to wait out.
    monkeypatch.setattr('eponine.havresac.issuer.KEPT_FOR', 0.0)
    at = [1_800_000_000.0]
    to_havresac, to_eponine, push = Through(), Through(), Told()
    files = Files(ADDRESS, transport=to_havresac)
    settings = parse(SETTINGS)
    shelf = Shelf(tmp_path / 'kept', settings, now=lambda: at[0])
    server = eponine_app(tmp_path / 'e.sqlite3', now=lambda: at[0], files=files, pusher=push)
    service = create_app(tmp_path / 'kept', settings, Issuer('http://eponine', transport=to_eponine),
                         now=lambda: at[0], shelf=shelf)
    # Neither starts its hourly round here: each test says when.
    eponine, havresac = TestClient(server), TestClient(service)
    to_eponine.http, to_havresac.http = eponine, havresac
    yield World(eponine, havresac, shelf, server.state.store, to_eponine, files, push, tmp_path / 'kept', at)
    shelf.close()
    server.state.store.close()


def new_id() -> str:
    return secrets.token_hex(16)


def described(data: bytes, kind: str = 'image/png', label: str = 'A file', name: str = '') -> dict[str, Any]:
    whole, pieces = digest.of_bytes(data)
    return {'label': label, 'name': name, 'type': kind, 'size': len(data), 'digest': whole, 'pieces': pieces}


def announce(world: World, key: dict[str, str], bundle: str, *files: dict[str, Any], **more: Any) -> Any:
    return world.havresac.put(f'/v1/bundles/{bundle}', headers=key, json={'title': 'Voices', 'files': list(files), **more})


def send(world: World, key: dict[str, str], bundle: str, data: bytes, number: int = 0, only: set[int] | None = None) -> Any:
    answer = None
    for piece in range(digest.pieces_of(len(data))):
        if only is None or piece in only:
            answer = world.havresac.put(f'/v1/bundles/{bundle}/files/{number}/pieces/{piece}', headers=key,
                                        content=data[piece * digest.PIECE:(piece + 1) * digest.PIECE])
    return answer


def put(world: World, key: dict[str, str], data: bytes = PNG, kind: str = 'image/png', attached: bool = True, **more: Any) -> str:
    bundle = new_id()
    announce(world, key, bundle, described(data, kind, **more), attached=attached).raise_for_status()
    send(world, key, bundle, data).raise_for_status()
    return bundle


# -- in, and out again ----------------------------------------------------------------


def test_a_file_put_with_a_question_is_seen_by_its_owner(world: World) -> None:
    key, page = world.key('sam'), world.key('sam', 'client')
    bundle = put(world, key, name='C:\\sounds\\one.png')
    target = world.ask(key, bundle)
    given = world.ticket(page, target).json()
    assert given['address'] == ADDRESS

    seen = world.havresac.get('/v1/view', headers={'Authorization': f"Bearer {given['ticket']}"})
    assert seen.headers['access-control-allow-origin'] == '*'
    assert seen.json()['files'][0]['state'] == 'ready' and seen.json()['files'][0]['digest'] == digest.of_bytes(PNG)[0]
    assert 'missing' not in seen.json()['files'][0] and 'madeBy' not in seen.json()

    served = world.havresac.get(f"/f/{bundle}/0?t={given['ticket']}")
    assert served.content == PNG and served.headers['content-type'] == 'image/png'
    assert served.headers['x-content-type-options'] == 'nosniff' and served.headers['cache-control'] == 'private, no-store'
    assert 'sandbox' in served.headers['content-security-policy']
    assert served.headers['content-disposition'] == "inline; filename*=UTF-8''one.png"
    saved = world.havresac.get(f"/f/{bundle}/0?t={given['ticket']}&save=1")
    assert saved.headers['content-disposition'].startswith('attachment')


def test_a_player_can_ask_for_part_of_a_file(world: World) -> None:
    key, page = world.key('sam'), world.key('sam', 'client')
    bundle = put(world, key, MP3, 'audio/mpeg')
    ticket = world.ticket(page, world.ask(key, bundle)).json()['ticket']
    part = world.havresac.get(f'/f/{bundle}/0?t={ticket}', headers={'Range': 'bytes=10-19'})
    assert part.status_code == 206 and part.content == MP3[10:20]
    assert part.headers['content-range'] == f'bytes 10-19/{len(MP3)}'
    assert world.havresac.head(f'/f/{bundle}/0?t={ticket}').headers['accept-ranges'] == 'bytes'


def test_an_upload_is_taken_up_where_it_stopped(world: World) -> None:
    key, data, bundle = world.key('sam'), PNG + bytes(digest.PIECE + 100), new_id()
    assert announce(world, key, bundle, described(data)).json()['files'][0]['missing'] == [0, 1]
    assert send(world, key, bundle, data, only={1}).json() == {'state': 'waiting', 'missing': [0]}
    # Announced again just the same, as after a lost reply: nothing is lost.
    again = announce(world, key, bundle, described(data))
    assert again.status_code == 200 and again.json()['files'][0]['missing'] == [0]
    assert send(world, key, bundle, data, only={0}).json() == {'state': 'ready', 'missing': []}
    assert send(world, key, bundle, data, only={0}).status_code == 200
    assert (world.folder / 'files' / bundle / '0').read_bytes() == data
    assert world.on_disk() == [f'{bundle}/0']


def test_a_restart_keeps_what_had_arrived(world: World, tmp_path: Path) -> None:
    key, data, bundle = world.key('sam'), PNG + bytes(digest.PIECE), new_id()
    announce(world, key, bundle, described(data)).raise_for_status()
    send(world, key, bundle, data)
    # As a stop between the last piece and calling the file ready leaves it.
    (world.folder / 'files' / bundle / '0').rename(world.folder / 'files' / bundle / '0.part')
    with world.shelf._change() as db:
        db.execute("UPDATE files SET state = 'waiting'")
        db.executemany('INSERT INTO arrived VALUES (?, 0, ?)', [(bundle, 0), (bundle, 1)])
    again = Shelf(world.folder, parse(SETTINGS))
    assert again.file(bundle, 0)['state'] == 'ready' and again.path(bundle, 0).read_bytes() == data
    again.close()


# -- refusals, each told apart ----------------------------------------------------------


def test_what_is_refused_and_why(world: World) -> None:
    key = world.key('sam')

    def refusal(answer: Any) -> tuple[int, str]:
        return answer.status_code, answer.json()['code']

    big = {**described(PNG), 'size': 9 * 1024 * 1024 + 1}
    assert refusal(announce(world, key, new_id(), big)) == (413, 'too_large')
    for kind in ('text/html', 'image/svg+xml', 'application/zip', 'text/xml', 'application/javascript'):
        assert refusal(announce(world, key, new_id(), described(PNG, kind))) == (415, 'type_not_accepted'), kind
    assert refusal(announce(world, key, new_id(), {**described(PNG), 'digest': '0' * 64})) == (422, 'digest_mismatch')
    assert refusal(announce(world, key, 'SHORT', described(PNG))) == (422, 'malformed')
    assert refusal(announce(world, key, new_id(), described(PNG), extra=1)) == (422, 'malformed')

    bundle = new_id()
    announce(world, key, bundle, described(PNG)).raise_for_status()
    assert refusal(announce(world, key, bundle, described(MP3, 'audio/mpeg'))) == (409, 'id_taken')
    assert refusal(send(world, key, bundle, PNG[:-1] + b'x')) == (422, 'digest_mismatch')
    assert refusal(send(world, key, bundle, PNG, number=5)) == (404, 'not_found')
    assert world.on_disk() == []


def test_a_page_named_as_a_picture_is_refused_and_not_kept(world: World) -> None:
    key, page, bundle = world.key('sam'), b'<html><script>alert(1)</script>', new_id()
    announce(world, key, bundle, described(page)).raise_for_status()
    answer = send(world, key, bundle, page)
    assert (answer.status_code, answer.json()['code']) == (415, 'type_not_accepted')
    assert world.on_disk() == []
    assert world.havresac.get(f'/v1/bundles/{bundle}', headers=key).json()['files'][0]['state'] == 'refused'


def test_every_type_taken_has_its_own_check() -> None:
    # A web page called a text is one: it is served as text, and shown as text.
    for kind in set(endings(list(FAMILIES)).values()) - {'text/plain'}:
        assert not looks_like(kind, b'<html><body>hello</body></html>'), kind
        assert not looks_like(kind, b''), kind


def test_room_runs_out_per_person_and_for_the_disk(world: World) -> None:
    key = world.key('sam')
    world.shelf.settings = parse(SETTINGS.replace('leave_free_gb = 0', 'leave_free_gb = 1'))
    world.shelf.free = lambda _: 1024 ** 3 + 10
    assert announce(world, key, new_id(), described(PNG)).json()['code'] == 'no_space'
    world.shelf.free = lambda _: 1024 ** 4
    size = 9 * 1024 * 1024
    file = described(PNG + bytes(size - len(PNG)))
    world.shelf.settings = parse(SETTINGS + 'total_per_person_gb = 1\n')
    for _ in range(113):
        announce(world, key, new_id(), file).raise_for_status()
    full = announce(world, key, new_id(), file)
    assert (full.status_code, full.json()['code']) == (507, 'no_space')
    announce(world, world.key('ada'), new_id(), file).raise_for_status()


def test_a_request_larger_than_a_piece_is_refused(world: World) -> None:
    key, bundle = world.key('sam'), new_id()
    announce(world, key, bundle, described(PNG)).raise_for_status()
    answer = world.havresac.put(f'/v1/bundles/{bundle}/files/0/pieces/0', headers=key, content=bytes(digest.PIECE + 5000))
    assert answer.status_code == 413


# -- who may ------------------------------------------------------------------------------


def test_others_learn_nothing_of_a_bundle(world: World) -> None:
    key, other = world.key('sam'), world.key('ada')
    bundle = put(world, key)
    for method in ('GET', 'DELETE'):
        assert world.havresac.request(method, f'/v1/bundles/{bundle}', headers=other).status_code == 404
    assert send(world, other, bundle, PNG).status_code == 404
    assert world.havresac.get(f'/v1/bundles/{bundle}').json()['code'] == 'no_key'
    assert world.havresac.get(f'/v1/bundles/{bundle}', headers={'Authorization': 'Bearer nonsense'}).status_code == 401
    # A browser's key puts nothing here.
    assert announce(world, world.key('sam', 'client'), new_id(), described(PNG)).status_code == 403


def test_naming_someone_elses_bundle_in_ones_own_question_opens_nothing(world: World) -> None:
    bundle = put(world, world.key('sam'))
    thief, page = world.key('ada'), world.key('ada', 'client')
    ticket = world.ticket(page, world.ask(thief, bundle)).json()['ticket']
    assert world.havresac.get('/v1/view', headers={'Authorization': f'Bearer {ticket}'}).status_code == 404
    assert world.havresac.get(f'/f/{bundle}/0?t={ticket}').status_code == 404


def test_a_ticket_opens_only_its_own_bundle_and_only_for_a_while(world: World) -> None:
    key, page = world.key('sam'), world.key('sam', 'client')
    bundle, other = put(world, key), put(world, key, MP3, 'audio/mpeg')
    target = world.ask(key, bundle)
    ticket = world.ticket(page, target).json()['ticket']
    assert world.havresac.get(f'/f/{other}/0?t={ticket}').status_code == 404
    assert world.havresac.get('/v1/stored', headers={'Authorization': f'Bearer {ticket}'}).status_code == 403
    assert world.havresac.get('/v1/state', headers={'Authorization': f'Bearer {ticket}'}).status_code == 403
    body, _, signature = ticket.partition('.')
    for bad in ('', 'x', f'{body}.', f'{body}A.{signature}', f'{body}.{signature[:-1]}0' if signature[-1] != '0' else f'{body}.{signature[:-1]}1', 'é.é'):
        assert world.havresac.get(f'/f/{bundle}/0', params={'t': bad}).status_code == 401, bad
    world.at[0] += 5 * 3600
    assert world.havresac.get(f'/f/{bundle}/0?t={ticket}').status_code == 401


def test_a_ticket_ends_with_the_sign_in_it_was_given_to(world: World) -> None:
    key, page = world.key('sam'), world.key('sam', 'client')
    bundle = put(world, key)
    ticket = world.ticket(page, world.ask(key, bundle)).json()['ticket']
    assert world.havresac.get(f'/f/{bundle}/0?t={ticket}').status_code == 200
    world.store.revoke_key_secret(page['Authorization'].removeprefix('Bearer '))
    assert world.havresac.get(f'/f/{bundle}/0?t={ticket}').status_code == 401


def test_a_share_lets_someone_see_files_until_it_ends(world: World) -> None:
    key, page, friend = world.key('sam'), world.key('sam', 'client'), world.key('ada', 'client')
    bundle = put(world, key)
    target = world.ask(key, bundle)
    assert world.ticket(friend, target).status_code == 404
    shared = world.eponine.post('/v1/shares', headers=page, json={'machine': 'm', 'root': 'r', 'person': 'ada'})
    shared.raise_for_status()
    ticket = world.ticket(friend, target).json()['ticket']
    assert world.havresac.get(f'/f/{bundle}/0?t={ticket}').status_code == 200
    world.eponine.post(f"/v1/shares/{shared.json()['id']}/remove", headers=page).raise_for_status()
    assert world.havresac.get(f'/f/{bundle}/0?t={ticket}').status_code == 401


# -- when each goes ---------------------------------------------------------------------------


def test_files_go_a_week_after_the_question_is_settled(world: World) -> None:
    key = world.key('sam')
    bundle = put(world, key)
    target = world.ask(key, bundle)
    world.tend()
    world.later(30)
    world.tend()
    assert world.on_disk() == [f'{bundle}/0']
    world.queue(key, target, None)
    world.tend()
    world.later(6.9)
    world.tend()
    assert world.on_disk() == [f'{bundle}/0']
    world.later(0.2)
    world.tend()
    assert world.on_disk() == []
    said = world.havresac.get(f'/v1/bundles/{bundle}', headers=key).json()
    assert said['goneAt'] == world.at[0] and said['title'] == '' and said['files'][0]['state'] == 'gone'
    assert said['files'][0]['label'] == ''
    world.later(31)
    world.tend()
    assert world.havresac.get(f'/v1/bundles/{bundle}', headers=key).status_code == 404


def test_a_question_answered_between_two_rounds_still_lets_its_files_go_in_a_week(world: World) -> None:
    put(world, world.key('sam'))
    world.tend()
    world.later(7.1)
    world.tend()
    assert world.on_disk() == []


def test_unanswered_and_shared_files_go_by_their_own_age(world: World) -> None:
    key = world.key('sam')
    asked, shared = put(world, key), put(world, key, MP3, 'audio/mpeg', attached=False)
    target = world.ask(key, asked)
    for _ in range(3):
        world.later(9.9)
        world.tend()
    assert len(world.on_disk()) == 2
    world.later(1)
    world.tend()
    assert world.on_disk() == [f'{asked}/0'] and world.havresac.get(f'/v1/bundles/{shared}', headers=key).json()['goneAt']
    for _ in range(6):
        world.later(9.9)
        world.store.touch_target(target)
        world.tend()
    assert world.on_disk() == []


def test_nothing_goes_while_eponine_cannot_be_asked(world: World) -> None:
    bundle = put(world, world.key('sam'))
    world.later(400)
    world.to_eponine.is_down = True
    with pytest.raises(Unreachable):
        world.tend()
    assert world.on_disk() == [f'{bundle}/0']
    assert world.havresac.get(f'/f/{bundle}/0?t=anything').json()['code'] == 'try_later'


def test_an_eponine_without_havresac_is_not_taken_to_say_nothing_waits(world: World) -> None:
    bundle = put(world, world.key('sam'))
    world.later(400)
    world.to_eponine.http = TestClient(eponine_app(world.folder / 'other.sqlite3'))
    with pytest.raises(Unreachable):
        world.tend()
    assert world.on_disk() == [f'{bundle}/0']
    world.to_eponine.http.app.state.store.close()


def test_an_upload_nobody_finished_is_cleared(world: World) -> None:
    key, bundle, data = world.key('sam'), new_id(), PNG + bytes(digest.PIECE)
    announce(world, key, bundle, described(data)).raise_for_status()
    send(world, key, bundle, data, only={0})
    world.later(0.9)
    world.tend()
    assert world.on_disk() == [f'{bundle}/0.part']
    world.later(0.2)
    world.tend()
    assert world.on_disk() == []
    late = send(world, key, bundle, data, only={1})
    assert (late.status_code, late.json()['code']) == (410, 'not_wanted')


def test_an_upload_given_up_on_is_opened_again_by_the_same_announcement(world: World) -> None:
    key, bundle, data = world.key('sam'), new_id(), PNG + bytes(digest.PIECE)
    said = {'attached': True, 'project': 'narrator'}
    announce(world, key, bundle, described(data), described(MP3, 'audio/mpeg'), **said).raise_for_status()
    send(world, key, bundle, data, only={0})
    world.later(3)
    world.tend()
    assert world.havresac.get(f'/v1/bundles/{bundle}', headers=key).json()['goneAt']
    again = announce(world, key, bundle, described(data), described(MP3, 'audio/mpeg'), **said).json()
    assert again['goneAt'] is None and again['title'] == 'Voices'
    assert [file['missing'] for file in again['files']] == [[0, 1], [0]]
    send(world, key, bundle, MP3, number=1).raise_for_status()
    # One finished, and one given up on again: only that one starts afresh.
    world.later(1.1)
    world.tend()
    again = announce(world, key, bundle, described(data), described(MP3, 'audio/mpeg'), **said).json()
    assert [file['state'] for file in again['files']] == ['waiting', 'ready']
    assert send(world, key, bundle, data).json()['state'] == 'ready'
    world.tend()
    assert world.on_disk() == [f'{bundle}/0', f'{bundle}/1']


def test_what_was_withdrawn_is_not_opened_again(world: World) -> None:
    key, bundle = world.key('sam'), new_id()
    announce(world, key, bundle, described(PNG)).raise_for_status()
    world.havresac.delete(f'/v1/bundles/{bundle}', headers=key).raise_for_status()
    assert announce(world, key, bundle, described(PNG)).json()['files'][0]['state'] == 'gone'
    assert send(world, key, bundle, PNG).json()['code'] == 'not_wanted'


def test_a_tighter_limit_does_not_refuse_an_upload_under_way(world: World) -> None:
    key, bundle, data = world.key('sam'), new_id(), PNG + bytes(digest.PIECE)
    announce(world, key, bundle, described(data)).raise_for_status()
    world.shelf.settings = parse(SETTINGS.replace('attached_file_mb = 9', 'attached_file_mb = 1'))
    assert announce(world, key, bundle, described(data)).json()['files'][0]['missing'] == [0, 1]
    assert announce(world, key, new_id(), described(data)).json()['code'] == 'too_large'


def test_cleaning_up_mends_both_ways_and_leaves_what_is_not_its_own(world: World) -> None:
    import os

    key = world.key('sam')
    lost, kept = put(world, key), put(world, key, MP3, 'audio/mpeg')
    (world.folder / 'files' / lost / '0').unlink()
    stray = world.folder / 'files' / new_id()
    stray.mkdir()
    (stray / '3').write_bytes(b'left behind')
    (stray / 'notes.txt').write_text('a person put this here')
    fresh = world.folder / 'files' / kept / '7'
    fresh.write_bytes(b'just now')
    os.utime(stray / '3', (world.at[0] - 2 * DAY,) * 2)
    os.utime(stray / 'notes.txt', (world.at[0] - 2 * DAY,) * 2)
    os.utime(fresh, (world.at[0],) * 2)
    world.tend()
    assert world.on_disk() == sorted([f'{kept}/0', f'{kept}/7', f'{stray.name}/notes.txt'])
    assert world.shelf.file(lost, 0)['why'] == 'missing'


def test_a_change_of_settings_does_not_make_files_here_go_sooner(world: World) -> None:
    put(world, world.key('sam'), attached=False)
    world.shelf.settings = parse(SETTINGS + '[keep]\nshared_days = 1\n')
    world.later(10)
    world.tend()
    assert len(world.on_disk()) == 1


def test_a_tool_can_take_back_what_it_attached(world: World) -> None:
    key = world.key('sam')
    bundle = put(world, key)
    assert world.havresac.delete(f'/v1/bundles/{bundle}', headers=key).json() == {'gone': True}
    assert world.on_disk() == []


# -- the owner's page, and being told ------------------------------------------------------------


def manage(world: World, person: str) -> dict[str, str]:
    page = world.key(person, 'client')
    secret = page['Authorization'].removeprefix('Bearer ')
    sent = world.eponine.get('/docket/files', headers={'Cookie': f'docket_key={secret}'}, follow_redirects=False)
    assert sent.status_code == 303 and sent.headers['location'].startswith(f'{ADDRESS}/stored#')
    return {'Authorization': f"Bearer {sent.headers['location'].partition('#')[2]}"}


def test_the_owner_sees_everything_stored_and_may_keep_or_delete_it(world: World) -> None:
    key = world.key('sam')
    bundle = put(world, key)
    put(world, world.key('ada'))
    owner = manage(world, 'sam')
    all_ = world.havresac.get('/v1/stored', headers=owner).json()
    assert [one['id'] for one in all_['bundles']] == [bundle] and all_['usedBytes'] == len(PNG)
    assert world.havresac.get(f"/f/{bundle}/0?t={owner['Authorization'].removeprefix('Bearer ')}").content == PNG

    kept = world.havresac.post(f'/v1/stored/{bundle}/keep', headers=owner, json={'keepDays': 90}).json()
    assert kept['goesAt'] == world.at[0] + 90 * DAY and kept['reason'] == 'kept'
    forever = world.havresac.post(f'/v1/stored/{bundle}/keep', headers=owner, json={'keepForGood': True}).json()
    assert forever['goesAt'] is None
    other = manage(world, 'ada')
    assert world.havresac.delete(f'/v1/stored/{bundle}', headers=other).status_code == 404
    world.later(0.01)
    assert world.havresac.delete(f'/v1/stored/{bundle}', headers=owner).json() == {'gone': True}
    assert f'{bundle}/0' not in world.on_disk()


def test_the_way_to_the_stored_files_needs_a_sign_in(world: World) -> None:
    sent = world.eponine.get('/docket/files', follow_redirects=False)
    assert sent.status_code == 303 and sent.headers['location'] == '/docket'


def test_the_stored_page_is_locked_down(world: World) -> None:
    page = world.havresac.get('/stored')
    assert page.status_code == 200 and "default-src 'none'" in page.headers['content-security-policy']
    script = world.havresac.get('/page/stored.js').text
    for sink in ('innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval(', 'srcdoc'):
        assert sink not in script
    assert world.havresac.get('/page/stored.html').status_code == 404
    assert 'Disallow: /' in world.havresac.get('/robots.txt').text


def test_whoever_opens_an_address_here_reads_words_not_code(world: World) -> None:
    browser = {'Accept': 'text/html,application/xhtml+xml,*/*;q=0.8'}
    for path, status, words in [('/', 200, 'There is nothing to browse here'), ('/nowhere', 404, 'There is nothing here'),
                                (f'/f/{new_id()}/0?t=old', 401, 'This link has run out')]:
        page = world.havresac.get(path, headers=browser)
        assert (page.status_code, page.headers['content-type']) == (status, 'text/html; charset=utf-8'), path
        assert words in page.text and '{' not in page.text
        assert "default-src 'none'" in page.headers['content-security-policy']
    bundle = put(world, world.key('sam'))
    owner = manage(world, 'sam')['Authorization'].removeprefix('Bearer ')
    assert 'There is nothing here' in world.havresac.get(f'/f/{new_id()}/0?t={owner}', headers=browser).text
    world.to_eponine.is_down = True
    assert 'Try again in a minute' in world.havresac.get(f'/f/{bundle}/0?t={owner}', headers=browser).text
    # A program and a player still get what they can read.
    assert world.havresac.get('/nowhere').json() == {'detail': 'Not Found'}
    assert world.havresac.get('/v1/nowhere', headers=browser).json() == {'detail': 'Not Found'}


def test_a_person_is_told_once_before_flagged_files_go(world: World) -> None:
    key = world.key('sam')
    bundles = [put(world, key, attached=False), put(world, key, MP3, 'audio/mpeg', attached=False)]
    owner = manage(world, 'sam')
    for bundle in bundles:
        world.havresac.post(f'/v1/stored/{bundle}/keep', headers=owner, json={'notice': True}).raise_for_status()
    world.tend()
    world.files.pass_on(world.store, world.push)
    assert world.push.said == []
    world.later(27.5)
    world.tend()
    world.push.takes = 0
    world.files.pass_on(world.store, world.push)
    world.push.takes = 1
    world.files.pass_on(world.store, world.push)
    world.files.pass_on(world.store, world.push)
    # Tried again when no device took it; then once, for both together.
    assert [person for person, _ in world.push.said] == [world.people['sam']] * 2
    assert 'Voices' not in world.push.said[0][1] and 'See Files' in world.push.said[0][1]


def test_someone_is_told_when_cleaning_up_has_stopped(world: World) -> None:
    world.key('sam')
    world.store.note('backup_watcher', str(world.people['sam']))
    world.tend()
    world.later(1)
    world.files.pass_on(world.store, world.push)
    assert world.push.said == []
    world.later(2)
    world.files.pass_on(world.store, world.push)
    world.files.pass_on(world.store, world.push)
    assert world.push.said == [(world.people['sam'], 'The file service has not cleaned up for 3 days.')]


def test_someone_is_told_when_havresac_does_not_answer(world: World) -> None:
    world.key('sam')
    world.store.note('backup_watcher', str(world.people['sam']))
    down = Through()
    down.is_down = True
    files = Files(ADDRESS, transport=down)
    files.pass_on(world.store, world.push)
    assert world.push.said == [] and world.store.noted(FIRST_ASKED) is not None
    world.later(2.1)
    files.pass_on(world.store, world.push)
    assert world.push.said == [(world.people['sam'], 'The file service has not answered for 2 days.')]


# -- Eponine's side alone -------------------------------------------------------------------------


def test_eponine_without_havresac_says_so(tmp_path: Path) -> None:
    app = eponine_app(tmp_path / 'e.sqlite3')
    with TestClient(app) as http:
        sam = app.state.store.add_person('sam')
        app.state.store.add_key(sam, 'x', 'session', set(), 'secret')
        key = {'Authorization': 'Bearer secret'}
        assert http.get('/v1/files', headers=key).json() == {'address': None}
        assert http.get('/v1/files').status_code == 401
        assert http.get('/v1/files/whoami', headers=key).status_code == 404
        assert http.post('/v1/files/in-use', json={'bundles': []}).status_code == 404
        assert 'files.example' not in http.get('/docket').headers['content-security-policy']


def test_the_docket_page_may_show_files_but_run_none_of_their_scripts(world: World) -> None:
    policy = world.eponine.get('/docket').headers['content-security-policy']
    parts = dict(part.strip().split(' ', 1) for part in policy.split(';'))
    assert parts['script-src'] == "'self'"
    for what in ('img-src', 'media-src', 'connect-src', 'frame-src'):
        assert ADDRESS in parts[what]
    assert ADDRESS not in world.eponine.get('/docket/keys').headers['content-security-policy']


def test_a_ticket_of_another_server_is_no_good(world: World, tmp_path: Path) -> None:
    other = Store(tmp_path / 'other.sqlite3', now=lambda: world.at[0])
    ticket = make_ticket(other, 'server', 0)['ticket']
    other.close()
    assert world.eponine.post('/v1/files/tickets/check', json={'ticket': ticket}).status_code == 401


# -- the settings file, and the command --------------------------------------------------------------


def test_settings_that_cannot_be_right_are_refused_by_name() -> None:
    for text, named in [('', 'server is needed'), (SETTINGS + 'atached_mb = 3\n', 'sizes.atached_mb is not a setting'),
                        (SETTINGS.replace(ADDRESS, 'files.example.com'), 'server.address'),
                        (SETTINGS.replace(ADDRESS, ADDRESS + "/x;script-src *"), 'server.address'),
                        (SETTINGS + '[keep]\nshared_days = 0\n', 'keep.shared_days'),
                        (SETTINGS + '[keep]\nshared_days = "7"\n', 'keep.shared_days'),
                        (SETTINGS + '[types]\nattached = ["html"]\n', 'types.attached'), ('[server', 'TOML')]:
        with pytest.raises(BadSettings, match=named.replace('.', r'\.')):
            parse(text)


def test_the_example_settings_are_the_ones_in_force_without_them() -> None:
    example = (Path(__file__).parent.parent / 'deploy' / 'havresac.toml').read_text(encoding='utf-8')
    assert parse(example) == parse('[server]\naddress = "https://files.example.com"\n')


def test_the_command_says_what_is_wrong(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = tmp_path / 'havresac.toml'
    assert main(['--config', str(file), 'check']) == 1
    assert 'there is no such file' in capsys.readouterr().err
    file.write_text(SETTINGS)
    assert main(['--config', str(file), 'check']) == 0
    assert '"attached_file_mb": 9' in capsys.readouterr().out
    assert main(['--config', str(file), '--data', str(tmp_path / 'd'), 'serve', '--host', '0.0.0.0']) == 1
    assert 'Refusing to serve plain HTTP' in capsys.readouterr().err


def test_limits_are_told_to_whoever_asks(world: World) -> None:
    said = world.havresac.get('/v1/limits').json()
    assert said['fileBytes'] == 9 * 1024 * 1024 and said['types']['mp3'] == 'audio/mpeg' and 'svg' not in said['types']


def test_havresac_uses_nothing_of_eponines_data() -> None:
    """It could be moved to another machine: it reaches Eponine only by asking."""
    folder = Path(__file__).parent.parent / 'src' / 'eponine' / 'havresac'
    for file in folder.glob('*.py'):
        for node in ast.walk(ast.parse(file.read_text(encoding='utf-8'))):
            if isinstance(node, ast.ImportFrom) and node.level == 2:
                named = {node.module} if node.module else {one.name for one in node.names}
                assert named <= {'bodycap', 'callers', 'models', 'settings', 'is_free', 'is_loopback'}, file.name


PAGE = b'<!DOCTYPE html><p>Hello</p>'
PAGES = 'https://pages.example.com'


def test_a_tools_page_is_taken_only_where_there_is_an_address_for_it(world: World) -> None:
    key = world.key('sam')
    assert announce(world, key, new_id(), described(PAGE, 'text/html')).json()['code'] == 'type_not_accepted'
    assert world.havresac.get('/v1/limits').json()['page'] is None
    with pytest.raises(BadSettings, match='another address'):
        parse(SETTINGS.replace('[sizes]', f'pages = "{ADDRESS}"\n[sizes]'))


def test_a_tools_page_and_everything_else_are_never_at_one_address(world: World, tmp_path: Path) -> None:
    settings = parse(SETTINGS.replace('[sizes]', f'pages = "{PAGES}"\n[sizes]'))
    world.shelf.settings = settings
    app = create_app(tmp_path / 'kept', settings, Issuer('http://eponine', transport=world.to_eponine), now=lambda: world.at[0], shelf=world.shelf)
    files, pages = TestClient(app, base_url=ADDRESS), TestClient(app, base_url=PAGES)
    world.havresac = files
    key, page = world.key('sam'), world.key('sam', 'client')
    bundle = new_id()
    announce(world, key, bundle, described(PNG), described(PAGE, 'text/html', 'Page')).raise_for_status()
    send(world, key, bundle, PNG)
    send(world, key, bundle, PAGE, 1)
    given = world.ticket(page, world.ask(key, bundle)).json()['ticket']

    served = pages.get(f'/made/{bundle}/1', params={'t': given})
    policy = served.headers['content-security-policy']
    assert served.content == PAGE and served.headers['content-type'] == 'text/html; charset=utf-8'
    assert policy.startswith("sandbox allow-scripts; default-src 'none'") and "connect-src 'none'" in policy
    assert 'allow-same-origin' not in policy
    assert files.get(f'/made/{bundle}/1', params={'t': given}).status_code == 404
    assert files.get(f'/f/{bundle}/1', params={'t': given}).status_code == 404, 'nor as a file'
    assert pages.get(f'/made/{bundle}/0', params={'t': given}).status_code == 404, 'a picture is no page'
    assert pages.get(f'/made/{bundle}/1', params={'t': 'x.y'}).status_code == 401
    for path in ('/', '/stored', '/v1/limits', '/v1/health', f'/f/{bundle}/0?t={given}'):
        assert pages.get(path).status_code == 404, path
    not_one = announce(world, key, new_id(), described(b'hello there', 'text/html'))
    assert not_one.status_code == 200
    assert send(world, key, not_one.json()['id'], b'hello there').json()['code'] == 'type_not_accepted'
