"""Files on the docket page, and the page of everything stored, in a real
browser with a real Eponine and a real Havresac."""

from __future__ import annotations

import io
import json
import re
import secrets
import socket
import threading
import time
import wave
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
import pytest

pytest.importorskip('playwright')

import uvicorn  # noqa: E402
from playwright.sync_api import expect  # noqa: E402

from eponine.api.files import Files  # noqa: E402
from eponine.app import create_app as eponine_app  # noqa: E402
from eponine.havresac import digest  # noqa: E402
from eponine.havresac.app import create_app  # noqa: E402
from eponine.havresac.config import parse  # noqa: E402
from test_browser import bound, settings, sign_in  # noqa: E402

PASSWORD = 'correct horse battery'


def sound(seconds: int = 20) -> bytes:
    made = io.BytesIO()
    with wave.open(made, 'wb') as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(8000)
        file.writeframes(bytes(16000 * seconds))
    return made.getvalue()


#: One grey pixel.
PNG = bytes.fromhex('89504e470d0a1a0a0000000d49484452000000010000000108000000003a7e9b55'
                    '0000000a49444154789c6368000000820081dd436af40000000049454e44ae426082')


@dataclass
class Both:
    url: str
    files: str
    eponine: Any
    havresac: Any
    key: dict[str, str]
    pages: str = ''


def run(app: Any, listener: socket.socket) -> tuple[uvicorn.Server, threading.Thread]:
    server = uvicorn.Server(uvicorn.Config(app, log_level='critical', timeout_graceful_shutdown=1))
    thread = threading.Thread(target=server.run, args=([listener],), daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    return server, thread


@pytest.fixture
def both(tmp_path: Path) -> Iterator[Both]:
    listeners = bound(), bound()
    ports = [one.getsockname()[1] for one in listeners]
    url, files = (f'http://127.0.0.1:{port}' for port in ports)
    pages = f'http://localhost:{ports[1]}'   # The same service by another name.
    settings = parse(f'[server]\naddress = "{files}"\neponine = "{url}"\npages = "{pages}"\n[sizes]\nleave_free_gb = 0\n')
    server = eponine_app(tmp_path / 'e.sqlite3', files=Files(files, pages=pages))
    service = create_app(tmp_path / 'kept', settings)
    running = [run(server, listeners[0]), run(service, listeners[1])]
    store = server.state.store
    barry = store.add_person('barry')
    store.set_password(barry, PASSWORD)
    secret = secrets.token_urlsafe(16)
    store.add_key(barry, 'voices', 'session', set(), secret)
    yield Both(url, files, server, service, {'Authorization': f'Bearer {secret}'}, pages)
    for one, thread in reversed(running):
        one.should_exit = True
        thread.join(timeout=5)


def described(label: str, kind: str, data: bytes) -> dict[str, Any]:
    whole, pieces = digest.of_bytes(data)
    return {'label': label, 'type': kind, 'size': len(data), 'digest': whole, 'pieces': pieces}


def queue(both: Both, bundle: str, files: list[dict[str, Any]], *more: dict[str, Any]) -> None:
    with httpx2.Client(base_url=both.url, headers=both.key) as http:
        target = http.post('/v1/targets', json={'tool': 'cc-docket', 'session': 's1', 'name': 'voices', 'cwd': 'c',
                                                'root': 'r', 'machine': 'm'}).json()['target']
        items = [{'id': 'q1', 'kind': 'question', 'title': 'Which voice?', 'status': 'open', 'meta': {}, 'content': {
            'options': ['Voice 1', 'Voice 2'], 'files': {'bundle': bundle, 'digest': digest.METHOD, 'items': [
                {name: one[name] for name in ('label', 'type', 'size', 'digest')} for one in files]}}}]
        http.put(f'/v1/targets/{target}/items', json={'items': [*items, *more]}).raise_for_status()


def upload(both: Both, bundle: str, files: list[tuple[dict[str, Any], bytes]]) -> None:
    with httpx2.Client(base_url=both.files, headers=both.key) as http:
        http.put(f'/v1/bundles/{bundle}', json={'title': 'Voices <b>to compare</b>', 'project': 'narrator', 'attached': True,
                                                'files': [one for one, _ in files]}).raise_for_status()
        for number, (_, data) in enumerate(files):
            http.put(f'/v1/bundles/{bundle}/files/{number}/pieces/0', content=data).raise_for_status()


def playing(page: Any) -> dict[str, Any]:
    return json.loads(page.evaluate("""() => { const a = document.querySelector('.files audio');
        return JSON.stringify({ paused: a.paused, at: a.currentTime, long: a.duration, mark: a.mark || null }); }"""))


def test_recordings_play_on_the_page_and_go_on_while_the_queue_changes(both: Both, page: Any) -> None:
    said: list[str] = []
    page.on('console', lambda message: said.append(message.text) if message.type == 'error' else None)
    clip, picture, bundle = sound(), PNG, secrets.token_hex(16)
    files = [(described('Voice 1', 'audio/wav', clip), clip), (described('The waveform', 'image/png', picture), picture)]
    upload(both, bundle, files)
    queue(both, bundle, [one for one, _ in files])
    sign_in(page, both)
    row = page.locator('.item-row')
    expect(row).to_contain_text('2 files')
    said.clear()  # Asked who it was before anyone had signed in.
    row.click()
    expect(page.locator('.files audio')).to_be_visible()
    page.wait_for_function("() => document.querySelector('.files audio').readyState >= 1")
    assert round(playing(page)['long']) == 20
    page.wait_for_function("() => document.querySelector('.files img').naturalWidth === 1")

    page.evaluate("""async () => { const a = document.querySelector('.files audio'); a.mark = 'same'; a.muted = true;
        a.currentTime = 12; await a.play(); }""")
    queue(both, bundle, [one for one, _ in files], {'id': 'q2', 'kind': 'question', 'title': 'Another', 'status': 'open',
                                                    'meta': {}, 'content': {}})
    page.locator('.item-row', has_text='Another').wait_for()
    # Picking up a new item redrew the list; the player is the same one, still going.
    page.wait_for_timeout(300)
    now = playing(page)
    assert now['mark'] == 'same' and now['paused'] is False and now['at'] > 12
    # An answer works as ever with files on the question, and is signed for them.
    page.get_by_role('button', name='Voice 2').click()
    expect(page.locator('.item').first).to_contain_text('Voice 2')
    assert said == []


def test_the_bar_fits_a_phone(both: Both, page: Any) -> None:
    for width in (420, 375):
        page.set_viewport_size({'width': width, 'height': 800})
        page.goto(both.url + '/docket')
        if width == 420:
            sign_in(page, both)
        expect(page.locator('#link')).to_have_text('Live')
        link, who = page.evaluate('''() => ['link', 'who'].map(id => { const node = document.getElementById(id);
            return { right: node.getBoundingClientRect().right, left: node.getBoundingClientRect().left,
                     cut: node.scrollWidth > node.clientWidth }; })''')
        assert not link['cut'] and link['right'] <= who['left'], width
        assert page.evaluate('() => document.documentElement.scrollWidth <= window.innerWidth'), width


def test_files_appear_by_themselves_when_they_arrive_after_the_question(both: Both, page: Any) -> None:
    clip, bundle = sound(1), secrets.token_hex(16)
    file = described('Voice 1', 'audio/wav', clip)
    queue(both, bundle, [file])
    sign_in(page, both)
    page.locator('.item-row').click()
    expect(page.locator('.files')).to_contain_text('Not here yet')
    expect(page.get_by_role('button', name='Voice 1')).to_be_enabled()
    upload(both, bundle, [(file, clip)])
    expect(page.locator('.files audio')).to_be_visible(timeout=9000)


def test_a_file_that_is_not_the_one_asked_with_is_not_shown(both: Both, page: Any) -> None:
    clip, other, bundle = sound(1), sound(2), secrets.token_hex(16)
    upload(both, bundle, [(described('Voice 1', 'audio/wav', other), other)])
    queue(both, bundle, [described('Voice 1', 'audio/wav', clip)])
    sign_in(page, both)
    page.locator('.item-row').click()
    expect(page.locator('.files')).to_contain_text('not the file the question was asked with')
    expect(page.locator('.files audio')).to_have_count(0)


def test_everything_stored_is_shown_kept_and_deleted_from_its_own_page(both: Both, page: Any) -> None:
    clip, bundle = sound(1), secrets.token_hex(16)
    file = described('Voice 1', 'audio/wav', clip)
    upload(both, bundle, [(file, clip)])
    queue(both, bundle, [file])
    sign_in(page, both)
    settings(page)
    with page.context.expect_page() as opened:
        page.get_by_role('link', name='See, keep or delete stored files').click()
    stored = opened.value
    expect(stored.locator('article h2')).to_have_text('Voices <b>to compare</b>')
    assert stored.url == f'{both.files}/stored'
    expect(stored.locator('article')).to_contain_text('narrator')
    expect(stored.locator('#used')).to_contain_text('of 10 GB used')
    stored.reload()
    stored.get_by_role('button', name='Keep until I delete it').click()
    expect(stored.locator('article')).to_contain_text('Kept until you delete it.')
    stored.get_by_label(re.compile('before it goes')).check()
    expect(stored.get_by_label(re.compile('before it goes'))).to_be_checked()

    stored.on('dialog', lambda dialog: dialog.accept())
    stored.get_by_role('button', name='Delete now').click()
    expect(stored.locator('#used')).to_have_text('Nothing is stored.')
    page.reload()
    expect(page.locator('.files')).to_contain_text('Deleted')


def test_the_stored_page_opened_by_itself_says_how_to_get_there(both: Both, page: Any) -> None:
    page.goto(f'{both.files}/stored')
    expect(page.locator('#problem')).to_contain_text("Open this page from Files, in your docket's settings")
