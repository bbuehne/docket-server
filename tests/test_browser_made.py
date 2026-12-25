"""A page a tool made, framed on the review page: what it can show, and all
that it can't do, in a real browser with a real Eponine and a real Havresac."""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Iterator
from typing import Any

import httpx2
import pytest

pytest.importorskip('playwright')

from playwright.sync_api import expect  # noqa: E402

from test_browser import settings, sign_in  # noqa: E402
from test_browser_files import both, Both, described, upload  # noqa: E402, F401
from test_browser_templates import picture  # noqa: E402
from test_browser_votes import answers, opened  # noqa: E402

BUNDLE = 'm' * 32
START = '<!DOCTYPE html><meta charset="utf-8"><body><h1>Try each</h1><div id="out"></div><script>'
END = '</script></body>'


@pytest.fixture
def outside() -> Iterator[tuple[str, list[str]]]:
    """Another server: whatever reaches it got out."""
    reached: list[str] = []

    class Heard(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            reached.append(self.path)
            self.send_response(200)
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()

        do_POST = do_GET

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Heard)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{server.server_port}', reached
    server.shutdown()


def ask(both: Both, script: str, labels: tuple[str, ...] = ('Rust', 'Teal'), with_picture: bool = False,  # noqa: F811
        digest: str | None = None, title: str = 'Which colour?', is_there: bool = False, **asks: Any) -> str:
    made = []
    items: list[dict[str, Any]] = [{'label': label} for label in labels]
    if with_picture:
        data = picture(15, 118, 110)
        made.append((described('Room', 'image/png', data), data))
        items.insert(0, {name: made[0][0][name] for name in ('label', 'type', 'size', 'digest')})
    page = (START + script + END).encode()
    made.append((described('Page', 'text/html', page), page))
    if not is_there:
        upload(both, BUNDLE, made)
    files = {'bundle': BUNDLE, 'digest': 'sha256-4mib', 'items': items,
             'page': {'size': len(page), 'digest': digest or made[-1][0]['digest']}, **asks}
    with httpx2.Client(base_url=both.url, headers=both.key) as http_:
        target = http_.post('/v1/targets', json={'tool': 'cc-docket', 'session': 's1', 'name': 'rooms', 'cwd': 'c',
                                                 'root': 'r', 'machine': 'm'}).json()['target']
        http_.put(f'/v1/targets/{target}/items', json={'items': [
            {'id': 'q1', 'kind': 'question', 'title': title, 'status': 'open', 'meta': {},
             'content': {'options': [*labels, 'Neither'], 'files': files}}]}).raise_for_status()
    return target


def reviewed(both: Both, page: Any) -> Any:  # noqa: F811
    page.set_default_timeout(8000)
    sign_in(page, both)
    page.locator('.item').wait_for()
    return opened(page, 'Open the page')


def test_it_shows_its_files_and_points_but_only_the_person_votes(both: Both, page: Any, tmp_path: Any) -> None:  # noqa: F811
    target = ask(both, """
      addEventListener('message', event => {
        if (event.source !== parent || event.data.type !== 'docket:show') return;
        out.textContent = event.data.files.map(one => one.label).join(', ');
        const room = new Image(); room.onload = () => { out.dataset.width = room.naturalWidth; }; room.src = event.data.files[0].url;
        out.append(room);
        const teal = document.createElement('button'); teal.textContent = 'Try teal';
        teal.onclick = () => parent.postMessage({ type: 'docket:point', number: 2 }, '*'); document.body.append(teal);
      });""", with_picture=True, vote='one', comments=True)
    tab = reviewed(both, page)
    expect(tab.get_by_text('Page made by Claude. Never type a password here.')).to_be_visible()
    inside = tab.frame_locator('.made iframe')
    expect(inside.locator('#out')).to_have_attribute('data-width', '640')
    expect(inside.locator('#out')).to_contain_text('Room, Rust, Teal')
    inside.get_by_role('button', name='Try teal').click()
    expect(tab.locator('.file.pointed .file-name')).to_have_text('Teal')
    assert tab.locator('.pick[aria-pressed="true"]').count() == 0 and answers(both, target) == [], 'pointed at, not chosen'
    tab.locator('.file.pointed').get_by_role('button', name='Choose this one').click()
    tab.get_by_label('Comment on Teal').fill('Warm')
    tab.screenshot(path=str(tmp_path / 'made.png'))
    tab.get_by_role('button', name='Send to Claude').click()
    tab.get_by_text('Waiting for the session to take it').wait_for()
    [answer] = answers(both, target)
    assert (answer['body']['choices'], answer['body']['text']) == (['Teal'], 'About Teal: Warm')


def test_it_reaches_nothing_of_ours_and_nothing_outside(both: Both, page: Any, outside: Any) -> None:  # noqa: F811
    address, reached = outside
    ask(both, """
      const tried = {};
      const attempt = async (name, what) => { try { const got = await what(); tried[name] = got === undefined ? 'done' : String(got); } catch (error) { tried[name] = 'no'; } };
      const image = src => new Promise((yes, no) => { const one = new Image(); one.onload = yes; one.onerror = no; one.src = src; });
      (async () => {
        await attempt('docket', () => parent.document.title);
        await attempt('cookies', () => document.cookie);
        await attempt('storage', () => localStorage.length);
        await attempt('database', () => new Promise((yes, no) => { const one = indexedDB.open('x'); one.onsuccess = yes; one.onerror = no; }));
        await attempt('api', () => fetch('DOCKET/v1/targets', { credentials: 'include' }));
        await attempt('fetch', () => fetch('OUT/fetch', { mode: 'no-cors' }));
        await attempt('image', () => image('OUT/image'));
        await attempt('script', () => import('OUT/script.js'));
        await attempt('window', () => { if (!open('OUT/window')) throw 0; });
        await attempt('top', () => { top.location = 'OUT/top'; });
        navigator.sendBeacon('OUT/beacon', 'x');
        try { new WebSocket('OUT/socket'.replace('http', 'ws')); } catch {}
        const form = document.createElement('form'); form.action = 'OUT/form'; document.body.append(form); form.submit();
        const link = document.createElement('link'); link.rel = 'prefetch'; link.href = 'OUT/prefetch'; document.head.append(link);
        const css = document.createElement('style'); css.textContent = 'body { background: url(OUT/css) } @import "OUT/import";'; document.head.append(css);
        const inner = document.createElement('iframe'); inner.src = 'OUT/frame'; document.body.append(inner);
        for (const data of [{ type: 'docket:point', number: 99 }, { type: 'docket:point', number: '1' }, null, 'x', { type: 'answer', choices: ['Rust'] }]) parent.postMessage(data, '*');
        out.textContent = JSON.stringify(tried);
        setTimeout(() => { location = 'OUT/away'; }, 600);
      })();""".replace('OUT', address).replace('DOCKET', both.url), vote='one')
    tab = reviewed(both, page)
    out = tab.frame_locator('.made iframe').locator('#out')
    expect(out).to_contain_text('{')
    tried = json.loads(out.text_content())
    assert set(tried.values()) == {'no'}, tried
    tab.wait_for_timeout(1500)
    assert reached == []
    assert tab.url.startswith(both.url) and len(tab.context.pages) == 2
    assert tab.locator('.pick[aria-pressed="true"], .pointed').count() == 0
    expect(tab.get_by_role('button', name='Send to Claude')).to_be_disabled()


def test_a_page_other_than_the_one_asked_with_is_not_shown(both: Both, page: Any) -> None:  # noqa: F811
    ask(both, 'out.textContent = 1;', digest='0' * 64, vote='one')
    tab = reviewed(both, page)
    expect(tab.get_by_text('This is not the page the question was asked with, so it is not shown.')).to_be_visible()
    assert tab.locator('iframe').count() == 0
    expect(tab.get_by_role('button', name='Choose this one').first).to_be_visible()


def test_a_page_with_nothing_to_vote_on_is_answered_as_any_question(both: Both, page: Any) -> None:  # noqa: F811
    target = ask(both, 'out.textContent = "Here";')
    tab = reviewed(both, page)
    expect(tab.frame_locator('.made iframe').locator('#out')).to_have_text('Here')
    tab.get_by_role('button', name='Rust', exact=True).click()
    tab.get_by_text('Waiting for the session to take it').wait_for()
    assert answers(both, target)[0]['body']['choices'] == ['Rust']


def test_it_fits_a_phone(both: Both, page: Any, tmp_path: Any) -> None:  # noqa: F811
    ask(both, 'out.textContent = "Here";', vote='one', comments=True)
    page.set_viewport_size({'width': 360, 'height': 800})
    tab = reviewed(both, page)
    tab.set_viewport_size({'width': 360, 'height': 800})
    tab.locator('.made iframe').wait_for()
    assert tab.evaluate('document.documentElement.scrollWidth') <= 360
    tab.screenshot(path=str(tmp_path / 'phone.png'), full_page=True)


def test_what_was_done_in_it_outlasts_news_on_the_docket(both: Both, page: Any) -> None:  # noqa: F811
    script = """
      const press = document.createElement('button'); let times = 0; press.textContent = 'Turn';
      press.onclick = () => { out.textContent = `Turned ${++times}`; }; document.body.append(press);"""
    ask(both, script, vote='one', comments=True)
    tab = reviewed(both, page)
    inside = tab.frame_locator('.made iframe')
    inside.get_by_role('button', name='Turn').click()
    tab.locator('.file').first.get_by_role('button', name='Choose this one').click()
    ask(both, script, title='Which colour now?', is_there=True, vote='one', comments=True)
    expect(tab.locator('.title', has_text='Which colour now?')).to_be_visible()
    expect(inside.locator('#out')).to_have_text('Turned 1')


def test_a_page_is_kept_used_again_and_changed(both: Both, page: Any, tmp_path: Any) -> None:  # noqa: F811
    script = "addEventListener('message', event => { out.textContent = '%s ' + event.data.files.length; });"
    ask(both, script % 'First', with_picture=True, vote='one')
    tab = reviewed(both, page)
    tab.get_by_text('Keep as a template').click()
    tab.get_by_label('Name of the template').fill('Colours <b>on a room</b>')
    tab.get_by_label('What it is for').fill('Trying colours')
    tab.screenshot(path=str(tmp_path / 'keep.png'), full_page=True)
    tab.get_by_role('button', name='Keep', exact=True).click()
    tab.get_by_text('Kept as the template "Colours <b>on a room</b>"').wait_for()
    with httpx2.Client(base_url=both.files, headers=both.key) as http_:
        [kept] = http_.get('/v1/templates').json()['templates']
    tab.close()

    # Used on another question: no page of its own among the files.
    data = picture(180, 83, 9)
    one = described('Hall', 'image/png', data)
    bundle = 'n' * 32
    upload(both, bundle, [(one, data)])
    items = [{name: one[name] for name in ('label', 'type', 'size', 'digest')}, {'label': 'Rust'}]

    def asked(files: dict[str, Any]) -> None:
        with httpx2.Client(base_url=both.url, headers=both.key) as http_:
            target = http_.post('/v1/targets', json={'tool': 'cc-docket', 'session': 's1', 'name': 'rooms', 'cwd': 'c',
                                                     'root': 'r', 'machine': 'm'}).json()['target']
            http_.put(f'/v1/targets/{target}/items', json={'items': [
                {'id': 'q2', 'kind': 'question', 'title': 'And the hall?', 'status': 'open', 'meta': {},
                 'content': {'options': [], 'files': {'digest': 'sha256-4mib', 'items': items, 'vote': 'one', **files}}}]}).raise_for_status()

    asked({'bundle': bundle, 'page': {'template': kept['id'], 'size': kept['size'], 'digest': kept['digest']}})
    page.locator('.item-row', has_text='And the hall?').click()
    tab = opened(page, 'Open the page')
    expect(tab.frame_locator('.made iframe').locator('#out')).to_have_text('First 2')
    expect(tab.locator('.file img')).to_have_count(0)
    assert tab.get_by_text('Keep as a template').count() == 0
    tab.close()

    # A new version is used once it is accepted.
    new = (START + script % 'Second' + END).encode()
    upload(both, 'o' * 32, [(one, data), (described('Page', 'text/html', new), new)])
    asked({'bundle': 'o' * 32, 'page': {'changes': kept['id'], 'size': len(new), 'digest': described('Page', 'text/html', new)['digest']}})
    tab = opened(page, 'Open the page')
    expect(tab.frame_locator('.made iframe').locator('#out')).to_have_text('Second 2')
    tab.get_by_role('button', name='Use this version from now on').click()
    tab.get_by_text('Kept as the template').wait_for()
    tab.close()

    settings(page)
    with page.context.expect_page() as made:
        page.get_by_role('link', name='See, keep or delete stored files').click()
    stored = made.value
    stored.get_by_text('In use: version 2').wait_for()
    stored.screenshot(path=str(tmp_path / 'stored.png'))
    expect(stored.get_by_label('Name', exact=True)).to_have_value('Colours <b>on a room</b>')
    stored.get_by_role('button', name='Use version 1').click()
    stored.get_by_text('In use: version 1').wait_for()
    stored.on('dialog', lambda dialog: dialog.accept())
    stored.get_by_role('button', name='Delete the template').click()
    expect(stored.locator('#templates')).to_be_hidden()
