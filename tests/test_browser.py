"""The docket page in a real browser (Playwright's Chromium), against a real
server on a free port: what the hand checks did, run every time.

Skipped where Playwright isn't installed:
    uv add --dev pytest-playwright && uv run playwright install chromium
"""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx2
import pytest

pytest.importorskip('playwright')

import uvicorn  # noqa: E402
from playwright.sync_api import expect  # noqa: E402

from eponine.api.pages import page_bytes, page_files  # noqa: E402
from eponine.app import create_app  # noqa: E402
from eponine.signing import asked_digest, verifies  # noqa: E402
from eponine.store import Store  # noqa: E402

PASSWORD = 'correct horse battery'


@dataclass
class Live:
    db: Path
    listener: socket.socket
    session_key: str = ''

    def __post_init__(self) -> None:
        self.port: int = self.listener.getsockname()[1]

    def start(self) -> None:
        app = create_app(self.db)
        self.store: Store = app.state.store
        self.server = uvicorn.Server(uvicorn.Config(
            app, log_level='critical',
            # As `eponine serve` does, so a page left open doesn't hold it up.
            timeout_graceful_shutdown=1))
        if self.listener.fileno() < 0:
            self.listener = bound(self.port)  # Started again, at the same address.
        self.thread = threading.Thread(target=self.server.run, args=([self.listener],), daemon=True)
        self.thread.start()
        for _ in range(100):
            if self.server.started:
                break
            time.sleep(0.05)

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5)

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.port}'

    def as_session(self) -> dict[str, str]:
        return {'Authorization': f'Bearer {self.session_key}'}


def bound(port: int = 0) -> socket.socket:
    """A port of one's own, held until the server takes it over: tests running
    side by side could otherwise be given the same one."""
    listener = socket.socket()
    if os.name == 'posix':
        # There, a port just let go can't be taken again at once without it.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(('127.0.0.1', port))
    return listener


@pytest.fixture
def live(tmp_path: Path) -> Iterator[Live]:
    server = Live(tmp_path / 'docket.sqlite3', bound())
    server.start()
    barry = server.store.add_person('barry')
    server.store.set_password(barry, PASSWORD)
    server.session_key = 'dks_' + secrets.token_urlsafe(16)
    server.store.add_key(barry, 'test session', 'session', set(), server.session_key)
    yield server
    server.stop()


def queue(live: Live, *items: dict) -> str:
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        target = http.post('/v1/targets', json={'tool': 'cc-docket', 'session': 's1', 'name': 'bookshelf',
                                                'cwd': 'c', 'root': 'r', 'machine': 'm'}).json()['target']
        http.put(f'/v1/targets/{target}/items', json={'items': list(items)}).raise_for_status()
    return target


def take(live: Live, target: str) -> list[dict]:
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        return http.get(f'/v1/targets/{target}/responses', params={'wait': 0}).json()['responses']


def question(item_id: str = 'q1', title: str = 'Tabs or spaces?') -> dict:
    return {'id': item_id, 'kind': 'question', 'title': title, 'status': 'open',
            'content': {'options': ['Tabs', 'Spaces']}, 'meta': {}}


def option(page, label: str):
    return page.locator('.option', has_text=label)


def note(page, words: str):
    """What an open item says of the answer it was given."""
    return page.locator('.note', has_text=words)


def settings(page) -> None:
    page.get_by_role('button', name='Settings').click()


def leave(page, words: str = 'Sign out') -> None:
    page.locator('#open-settings:visible, #forget:visible').first.wait_for()
    if not page.locator('#forget').is_visible():
        settings(page)
    page.get_by_role('button', name=words).click()


def at_once(page) -> None:
    """Answers go at once, not after the seconds in which they can be undone."""
    page.context.add_init_script("localStorage.setItem('docket.undo', 'no')")


def sign_in(page, live: Live, where: str = '/docket') -> None:
    at_once(page)
    page.goto(live.url + where)
    page.get_by_label('Name', exact=True).fill('barry')
    page.get_by_label('Password', exact=True).fill(PASSWORD)
    page.get_by_role('button', name='Sign in').click()


def test_a_person_signs_in_answers_and_the_session_gets_a_signed_answer(page, live: Live) -> None:
    target = queue(live, question())
    page.goto(live.url + '/docket')
    page.get_by_label('Password', exact=True).fill('not the password')
    page.get_by_label('Name', exact=True).fill('barry')
    page.get_by_role('button', name='Sign in').click()
    page.get_by_text('that name and password do not match').wait_for()

    sign_in(page, live)
    page.locator('.item-row', has_text='Tabs or spaces?').click()
    option(page, 'Spaces').click()
    note(page, 'You: Spaces').wait_for()

    answer = take(live, target)[0]
    assert answer['body']['choices'] == ['Spaces']
    assert answer['signature'] is not None, 'the page signs what it sends'
    assert verifies(answer['signerKey'], answer['signed'], answer['signature']['value'])
    assert json.loads(answer['signed'])['choices'] == ['Spaces']
    assert json.loads(answer['signed'])['asked'] == asked_digest(question()), 'over the words it showed'


def test_signing_out_ends_this_browsers_key(page, live: Live) -> None:
    sign_in(page, live)
    leave(page, 'Sign out')
    page.get_by_text('Signed out.').wait_for()
    page.reload()
    page.get_by_role('heading', name='Sign in', exact=True).wait_for()
    assert all(row['revoked_at'] for row in live.store.keys_of(1) if row['label'].startswith('browser'))


def test_the_keys_page_issues_once_and_revokes(page, live: Live) -> None:
    sign_in(page, live, '/docket/keys')
    page.get_by_text('Its fingerprint:').wait_for()
    page.get_by_label('Name it for where it goes').fill('Dashboard (browser test)')
    page.get_by_label('What it is for').select_option('see')
    page.get_by_role('button', name='Issue').click()
    page.get_by_text('Copy this key now').wait_for()
    secret = page.get_by_label('The new key').input_value()
    assert secret.startswith('dkc_')
    page.get_by_role('button', name='Done').click()
    assert page.get_by_label('The new key').input_value() == ''

    page.once('dialog', lambda dialog: dialog.accept())
    page.locator('.key-row', has_text='Dashboard (browser test)').get_by_role('button', name='Revoke').click()
    page.get_by_text('1 revoked').wait_for()
    assert any(row['label'] == 'Dashboard (browser test)' and row['revoked_at'] for row in live.store.keys_of(1))


def test_a_machine_is_let_in_from_the_connect_page(page, live: Live) -> None:
    with httpx2.Client(base_url=live.url) as http:
        device = http.post('/v1/device', json={'label': 'Laptop, Claude Code (browser test)'}).json()
    sign_in(page, live, f"/docket/connect?code={device['userCode']}")
    page.get_by_text('Laptop, Claude Code (browser test)').wait_for()
    page.get_by_role('button', name='Approve').click()
    page.get_by_text('Approved.').wait_for()
    with httpx2.Client(base_url=live.url) as http:
        got = http.post('/v1/device/token', json={'deviceCode': device['deviceCode']}).json()
    assert got['status'] == 'approved' and got['key'].startswith('dks_')


def test_a_key_for_issue_lists_is_named_for_all_it_can_do(page, live: Live) -> None:
    sign_in(page, live, '/docket/keys')
    page.get_by_label('Name it for where it goes').fill('Tracker')
    page.get_by_label('What it is for').select_option('lists:publish')
    page.get_by_role('button', name='Issue').click()
    page.get_by_text('Copy this key now').wait_for()
    page.locator('.key-row', has_text='Tracker').get_by_text('publishes issue lists, nothing else').wait_for()
    assert [row['scopes'] for row in live.store.keys_of(1) if row['label'] == 'Tracker'] == ['lists:publish']

    with httpx2.Client(base_url=live.url) as http:
        started = http.post('/v1/device', json={'label': 'Editor', 'kind': 'client', 'scopes': ['lists:read']}).json()
    page.goto(f"{live.url}/docket/connect?code={started['userCode']}")
    page.get_by_text("It may read the lists of your projects' issues, and nothing else.").wait_for()


def test_one_answer_at_a_time_and_the_header_says_whose_docket(page, live: Live) -> None:
    target = queue(live, question())
    sign_in(page, live)
    page.get_by_text(f"barry · 127.0.0.1:{live.url.rsplit(':', 1)[1]}").wait_for()
    page.locator('.item-row', has_text='Tabs or spaces?').click()
    option(page, 'Spaces').click()
    note(page, 'You: Spaces').wait_for()
    # Sent and waiting for the session: no second answer is offered...
    assert option(page, 'Tabs').count() == 0
    # ...even after a reload, when only the server knows an answer is on its way.
    page.reload()
    # After a reload it is a compact row again, marked as answered.
    page.get_by_role('heading', name='On its way to Claude').wait_for()
    page.locator('.item-row', has_text='Tabs or spaces?').click()
    page.get_by_text('Waiting for the session').wait_for()
    assert option(page, 'Tabs').count() == 0
    assert len(take(live, target)) == 1


def test_an_answer_held_until_its_device_is_trusted_says_so_and_can_be_withdrawn(page, live: Live) -> None:
    target = queue(live, question())
    sign_in(page, live)
    page.locator('.item-row', has_text='Tabs or spaces?').click()
    option(page, 'Spaces').click()
    note(page, 'You: Spaces').wait_for()
    [given] = take(live, target)
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        http.post(f"/v1/targets/{target}/responses/{given['id']}/outcome",
                  json={'accepted': False, 'waiting': 'trust'}).raise_for_status()
    page.get_by_text('Waiting for you to trust this device in Claude Code').wait_for()
    assert given['signature']['key'] in page.get_by_text('Waiting for you to trust').inner_text()
    page.get_by_role('button', name='Withdraw this answer').click()
    # Withdrawn: the item can be answered again.
    option(page, 'Tabs').wait_for()


def test_what_became_of_an_answer_while_the_page_was_away_is_learned_on_its_return(page, live: Live) -> None:
    target = queue(live, question())
    sign_in(page, live)
    page.locator('.item-row', has_text='Tabs or spaces?').click()
    option(page, 'Spaces').click()
    note(page, 'With the session').or_(note(page, 'You: Spaces')).first.wait_for()
    [given] = take(live, target)
    note(page, 'With the session').wait_for()
    live.server.config.app.state.hub.read_again(live.store.person_by_name('barry')['id'])
    page.get_by_text('Reconnecting').wait_for()
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        http.post(f"/v1/targets/{target}/responses/{given['id']}/outcome", json={'accepted': True}).raise_for_status()
    page.get_by_text('Live', exact=True).wait_for()
    option(page, 'Tabs').wait_for()
    assert note(page, 'With the session').count() == 0


def test_clearing_what_claude_moved_on_from(page, live: Live) -> None:
    target = queue(live, {**question('q1', 'Use tabs?'), 'status': 'assumed', 'meta': {'assumption': 'Spaces'}},
                   {**question('q2', 'Port?'), 'status': 'assumed', 'meta': {'assumption': '7390'}}, question('q3', 'Open one'))
    sign_in(page, live)
    # What Claude chose is folded away at first; its heading says how many.
    page.locator('.item-row', has_text='Open one').wait_for()
    assert page.locator('.item-row', has_text='Use tabs?').count() == 0
    fold = page.get_by_role('button', name='Claude already chose (2)')
    assert fold.get_attribute('aria-expanded') == 'false'
    assert page.get_by_role('button', name='Keep all of these').count() == 0
    fold.click()
    assert fold.get_attribute('aria-expanded') == 'true'
    expect(page.locator('.item-row', has_text='Use tabs?')).to_contain_text('Went with: Spaces')
    # The browser remembers that it was opened.
    page.reload()
    page.locator('.item-row', has_text='Use tabs?').wait_for()
    page.once('dialog', lambda dialog: dialog.accept())
    page.get_by_role('button', name='Keep all of these (2)').click()
    page.get_by_role('button', name='Keep all of these').wait_for(state='hidden')
    sent = sorted((one['item'], one['action']) for one in take(live, target))
    assert sent == [('q1', 'keep'), ('q2', 'keep')]


def test_each_item_shows_its_id_and_search_finds_it(page, live: Live) -> None:
    queue(live, question('q78', 'Commit and push?'), question('q79', 'Replaces q78: commit now?'))
    sign_in(page, live)
    row = page.locator('.item-row', has_text='Commit and push?')
    assert row.locator('.item-id').inner_text() == 'q78'
    page.get_by_label('Search questions and tasks').fill('q79')
    page.locator('.item-row', has_text='Commit and push?').wait_for(state='detached')
    assert page.locator('.item-row .item-id').all_inner_texts() == ['q79']


def test_looking_at_another_question_sends_nothing(page, live: Live) -> None:
    target = queue(live, question('q1', 'Tabs or spaces?'), question('q2', 'Which port?'))
    sign_in(page, live)
    page.locator('.item-row', has_text='Tabs or spaces?').click()
    page.get_by_label('Your answer').fill('Half a thought')
    page.locator('.item-row', has_text='Which port?').click()
    expect(page.locator('.item .title')).to_have_text('Which port?')
    page.locator('.item-row', has_text='Tabs or spaces?').click()
    expect(page.get_by_label('Your answer')).to_have_value('Half a thought')
    assert take(live, target) == []


def test_the_theme_switch_changes_the_colours_and_is_remembered(page, live: Live) -> None:
    sign_in(page, live)
    page.get_by_text('Nothing waits for you.').wait_for()
    settings(page)
    background = lambda: page.evaluate('getComputedStyle(document.body).backgroundColor')  # noqa: E731
    page.emulate_media(color_scheme='light')
    assert page.get_by_role('button', name='Theme: auto').is_visible()
    light = background()
    page.get_by_role('button', name='Theme: auto').click()
    assert page.locator('html').get_attribute('data-theme') == 'dark'
    dark = background()
    assert dark != light and dark == 'rgb(24, 30, 40)'
    page.reload()
    settings(page)
    page.get_by_role('button', name='Theme: dark').wait_for()
    assert background() == dark, 'kept on this device'
    page.get_by_role('button', name='Theme: dark').click()
    assert page.locator('html').get_attribute('data-theme') == 'light'
    page.emulate_media(color_scheme='dark')
    assert background() == light, 'light wins over a dark device'


def test_sharing_a_project_from_its_page(page, live: Live) -> None:
    live.store.set_password(live.store.add_person('dana'), PASSWORD + ' 2')
    queue(live, question('q1', 'Tabs or spaces?'))
    sign_in(page, live)
    page.locator('.project-chip').first.click()
    page.locator('#about-project').get_by_role('button').click()
    page.get_by_text('Not shared with anyone.').wait_for()
    page.get_by_label('Person').fill('dana')
    page.get_by_label('Can answer').check()
    page.get_by_role('button', name='Share', exact=True).click()
    page.get_by_text('answers, with your OK').wait_for()
    [made] = [one for one in live.store.shares_given(1)]
    assert made['person_name'] == 'dana' and made['can_answer'] == 1 and made['straight_through'] == 0

    # Dana, whom it is shared with, mutes its notifications on its page.
    page.context.clear_cookies()
    page.goto(live.url + '/docket')
    page.get_by_label('Name', exact=True).fill('dana')
    page.get_by_label('Password', exact=True).fill(PASSWORD + ' 2')
    page.get_by_role('button', name='Sign in').click()
    page.locator('.project-chip').first.click()
    page.locator('#about-project').get_by_role('button').click()
    page.get_by_text('Shared with you by barry: you can answer').wait_for()
    page.get_by_role('button', name='Mute notifications').click()
    page.get_by_role('button', name='Unmute notifications').wait_for()
    page.get_by_text('Its notifications are muted').wait_for()
    target = live.store.targets_of(1)[0]
    assert live.store.is_muted(2, target)


def test_a_shared_project_comes_and_goes_on_an_open_page(page, live: Live) -> None:
    dana = live.store.add_person('dana')
    live.store.set_password(dana, PASSWORD)
    phone = 'dkc_' + secrets.token_urlsafe(16)
    live.store.add_key(1, 'phone', 'client', {'see', 'answer'}, phone)
    queue(live, question('q1', 'Tabs or spaces?'))
    page.goto(live.url + '/docket')
    page.get_by_label('Name', exact=True).fill('dana')
    page.get_by_label('Password', exact=True).fill(PASSWORD)
    page.get_by_role('button', name='Sign in').click()
    page.get_by_text('Live', exact=True).wait_for()
    asked = page.locator('.item-row', has_text='Tabs or spaces?')
    assert asked.count() == 0

    with httpx2.Client(base_url=live.url, headers={'Authorization': f'Bearer {phone}'}) as http:
        made = http.post('/v1/shares', json={'machine': 'm', 'root': 'r', 'person': 'dana'}).json()
        asked.wait_for()
        http.post(f'/v1/shares/{made["id"]}/remove').raise_for_status()
        expect(asked).to_have_count(0)


def test_a_stakeholder_question_from_draft_to_decision(page, live: Live) -> None:
    dana = live.store.add_person('dana')
    live.store.set_password(dana, PASSWORD + ' 2')
    target = queue(live, question('q1', 'Tabs or spaces?'))
    live.store.add_share(1, 'm', 'r', person_id=dana, stakeholder=True)
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        asked = http.post(f'/v1/targets/{target}/stakeholder-questions', json={
            'title': 'Should prices round to 5?', 'context': 'Nothing is built on them yet.',
            'options': ['Yes', 'No'], 'recommend': 'Yes'}).json()
    assert asked['state'] == 'draft'

    sign_in(page, live)
    page.get_by_role('heading', name='From people').wait_for()
    page.locator('.item-row', has_text='Should prices round').click()
    page.get_by_label('Question', exact=True).fill('Should prices round to 5 credits?')
    page.get_by_role('button', name='Send to stakeholders').click()
    page.get_by_text('No answers yet.').wait_for()

    page.context.clear_cookies()
    page.goto(live.url + '/docket')
    page.get_by_label('Name', exact=True).fill('dana')
    page.get_by_label('Password', exact=True).fill(PASSWORD + ' 2')
    page.get_by_role('button', name='Sign in').click()
    page.locator('.item-row', has_text='Should prices round to 5 credits?').wait_for()
    assert page.get_by_text('Tabs or spaces?').count() == 0, "a stakeholder sees nothing else of the project"
    page.get_by_role('button', name='No', exact=True).click()
    page.get_by_label('Your answer, in words').fill('Players like exact numbers.')
    page.get_by_role('button', name='Send my answer').click()
    page.get_by_text('Your answer: No: Players like exact numbers.').wait_for()

    page.context.clear_cookies()
    sign_in(page, live)
    page.locator('.item-row', has_text='Should prices round').click()
    page.get_by_text('dana: No: Players like exact numbers.').wait_for()
    page.get_by_role('button', name='Accept this').click()
    page.get_by_role('button', name='Decided (1)').wait_for()
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        [told] = http.get(f'/v1/targets/{target}/responses', params={'wait': 0}).json()['decisions']
    assert told['decision'] == 'No: Players like exact numbers.' and told['answeredBy'] == 'dana'


def test_a_projects_discord_channel_is_set_on_its_page_and_never_shown_back(page, live: Live) -> None:
    hook = 'https://discord.com/api/webhooks/123456789012345678/' + 'a' * 68
    queue(live, question('q1', 'Tabs or spaces?'))
    sign_in(page, live)
    page.locator('.project-chip').first.click()
    page.locator('#about-project').get_by_role('button').click()
    page.get_by_text('paste its webhook').wait_for()
    page.get_by_label('Discord channel webhook').fill('https://example.com/not-discord')
    page.get_by_role('button', name='Save', exact=True).click()
    page.get_by_text('not a Discord channel webhook').wait_for()
    page.get_by_label('Discord channel webhook').fill(hook)
    page.get_by_role('button', name='Save', exact=True).click()
    page.get_by_text('A Discord channel is told').wait_for()
    assert page.get_by_label('Discord channel webhook').input_value() == '', 'never shown back'
    assert hook not in page.content()
    page.get_by_role('button', name='Stop telling Discord').click()
    page.get_by_text('paste its webhook').wait_for()


def test_signing_out_leaves_nothing_of_the_person_on_screen(page, live: Live) -> None:
    dana = live.store.add_person('dana')
    target = queue(live, question('q1', 'A private question'))
    live.store.add_share(1, 'm', 'r', person_id=dana, stakeholder=True)
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        http.post(f'/v1/targets/{target}/stakeholder-questions', json={'title': 'A private plan'}).raise_for_status()
    sign_in(page, live)
    page.get_by_text('A private plan').first.wait_for()
    page.locator('.project-chip').first.click()
    page.locator('#about-project').get_by_role('button').click()
    page.get_by_text('paste its webhook').wait_for()
    # Something missing is left out, not written as the word "null".
    assert 'null' not in page.locator('main').inner_text()
    leave(page, 'Sign out')
    page.get_by_text('Signed out').first.wait_for()
    for section in ('#rail', '#queue', '#project-head', '#reading', '#settings', '#toast'):
        assert page.locator(section).inner_text().strip() == '' or page.locator(section).is_hidden(), section
    assert 'A private' not in page.content()


def test_an_answer_given_at_once_waits_to_be_signed(page, live: Live) -> None:
    held: list = []
    page.route('**/v1/signing-key', held.append)
    target = queue(live, question())
    sign_in(page, live)
    page.locator('.item-row', has_text='Tabs or spaces?').click()
    option(page, 'Spaces').click()
    page.wait_for_timeout(500)
    assert held and take(live, target) == [], 'not sent unsigned while the key is on its way'
    held[0].continue_()
    note(page, 'You: Spaces').wait_for()
    [given] = take(live, target)
    assert given['signature'] is not None


def test_a_server_that_goes_away_and_comes_back(page, live: Live) -> None:
    target = queue(live, question())
    sign_in(page, live)
    page.get_by_text('Live', exact=True).wait_for()
    page.locator('.item-row', has_text='Tabs or spaces?').click()

    live.stop()
    page.get_by_text('Reconnecting in').wait_for()
    option(page, 'Spaces').click()
    page.get_by_text("The server can't be reached just now.").wait_for()
    assert option(page, 'Spaces').is_enabled(), 'it can be tried again'

    live.start()
    page.get_by_text('Live', exact=True).wait_for()
    option(page, 'Spaces').click()
    note(page, 'You: Spaces').wait_for()
    [given] = take(live, target)
    assert given['body']['choices'] == ['Spaces'], 'sent once'


def test_a_page_left_open_over_an_update_says_so(page, live: Live) -> None:
    queue(live, question())
    sign_in(page, live)
    expect(page.locator('#link')).to_have_text('Live')
    live.stop()
    live.start()
    page.get_by_text('Reconnecting').wait_for()
    expect(page.locator('#link')).to_have_text('Live', timeout=15000)
    page.wait_for_timeout(500)
    expect(page.locator('#outdated')).to_be_hidden()  # the same version, back again

    files, name = page_files(), 'shared/dom.js'
    before = files[name]
    try:
        live.stop()
        files[name] = before + b'// newer\n'
        page_bytes.cache_clear()
        live.start()
        expect(page.locator('#outdated')).to_be_visible(timeout=15000)
        page.get_by_role('button', name='Reload').click()
        page.locator('.item-row').wait_for()
        expect(page.locator('#link')).to_have_text('Live')
        page.wait_for_timeout(500)
        expect(page.locator('#outdated')).to_be_hidden()
    finally:
        files[name] = before
        page_bytes.cache_clear()


def test_a_link_to_an_item_opens_it_past_the_filters(page, live: Live) -> None:
    target = queue(live, *[question(f'q{n}', f'Question number {n}') for n in range(1, 30)],
                   {**question('t1', 'A task apart'), 'kind': 'task', 'content': {}})
    sign_in(page, live)
    page.locator('.item-row', has_text='Question number 1').first.wait_for()
    # An open page is told by the service worker which one a click was about.
    page.get_by_role('button', name='Questions').click()
    page.evaluate("""hash => navigator.serviceWorker.dispatchEvent(new MessageEvent('message', { data: { open: hash } }))""",
                  f'#i/{target}/t1')
    task = page.locator(f'[data-key="{target}/t1"]')
    task.get_by_role('button', name='It is done').wait_for()
    expect(task).to_be_in_viewport()
    # A page opened by the click has it in its address.
    page.goto('about:blank')
    page.goto(f'{live.url}/docket#i/{target}/q29')
    asked = page.locator(f'[data-key="{target}/q29"]')
    asked.get_by_role('button', name='Spaces').wait_for()
    expect(asked).to_be_in_viewport()


def test_docket_and_eponines_own_pages_each_say_what_they_are(page, live: Live) -> None:
    trouble: list[str] = []
    page.on('pageerror', lambda error: trouble.append(str(error)))
    page.on('console', lambda said: trouble.append(said.text) if said.type == 'error' else None)
    queue(live, question())
    sign_in(page, live)
    page.locator('.item-row').first.wait_for()
    expect(page.locator('h1')).to_have_text('Docket')
    expect(page).to_have_title(re.compile('^Docket · barry'))
    settings(page)
    page.get_by_role('link', name='Keys').click()
    page.get_by_role('heading', name='Your keys').wait_for()
    expect(page.locator('h1')).to_have_text('Eponine')
    expect(page).to_have_title(re.compile('^Eponine · barry'))
    page.locator('.key-row').first.wait_for()
    assert 'null' not in page.locator('main').inner_text()
    page.get_by_role('link', name='Docket', exact=True).click()
    page.locator('.item-row').first.wait_for()
    # Signing out of either leaves nothing of the person's there.
    page.goto(live.url + '/docket/keys')
    page.locator('.key-row').first.wait_for()
    leave(page, 'Sign out')
    page.get_by_text('Signed out').first.wait_for()
    assert page.locator('.key-row').count() == 0 and page.locator('#keys').is_hidden()
    # A 401 is how the page learns nobody is signed in: the browser logs it.
    assert [one for one in trouble if '401' not in one and '404' not in one] == []


def test_each_row_says_how_long_it_has_waited(page, live: Live) -> None:
    page.clock.install(time='2026-03-05T15:30:00')
    now = page.evaluate('Date.now()')
    minute, hour, day = 60_000, 3_600_000, 86_400_000
    waits = {'0:30': ('<1m', minute // 2), '1:00': ('1m', minute), '10:00': ('10m', 10 * minute),
             '59:59': ('59m', hour - 1000), '1h': ('1h', hour), '23h59': ('23h', day - minute), '1d': ('1d', day),
             '7d': ('7d', 7 * day), '45d': ('45d', 45 * day), 'clock ahead': ('<1m', -5 * minute)}
    queue(live, *[{**question(f'q{n}', f'Asked {name}.'), 'meta': {'askedAt': now - ago}}
                  for n, (name, (_, ago)) in enumerate(waits.items())], question('q99', 'Nobody knows when'))
    sign_in(page, live)
    waited = lambda title: page.locator('.item-row', has_text=title).locator('time')  # noqa: E731
    for name, (words, _) in waits.items():
        expect(waited(f'Asked {name}.')).to_have_text(words)
    expect(waited('Asked 7d.')).to_have_attribute('title', re.compile(r'^Asked Feb 26, 3:30\sPM$'))
    expect(waited('Nobody knows when')).to_have_count(0)
    # It goes on counting while the page is only being looked at.
    page.clock.run_for(2 * minute)
    expect(waited('Asked 10:00.')).to_have_text('12m')
    # On a phone nothing runs off the side.
    page.set_viewport_size({'width': 375, 'height': 800})
    page.locator('body[data-size="phone"]').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth') <= 375
    page.get_by_role('button', name='See all').click()
    assert page.evaluate('document.documentElement.scrollWidth') <= 375
    page.goto(live.url + '/docket/keys')
    page.locator('.key-row').first.wait_for()
    assert page.evaluate('document.documentElement.scrollWidth') <= 375
