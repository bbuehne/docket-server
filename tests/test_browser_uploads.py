"""Files that stakeholders send in, in a real browser: added, gone on with after
a break, seen by their sender and the owner, and passed on by the tick."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
import pytest

pytest.importorskip('playwright')

from playwright.sync_api import expect  # noqa: E402
from test_browser import sign_in  # noqa: E402
from test_browser_files import PASSWORD, PNG, Both, both  # noqa: E402, F401

from eponine.havresac import digest  # noqa: E402

PICTURE = {'name': 'store.png', 'mimeType': 'image/png', 'buffer': PNG}


@dataclass
class Asked:
    both: Both
    target: str
    question: int
    browser: Any
    dana: int

    def http(self) -> httpx2.Client:
        return httpx2.Client(base_url=self.both.url, headers=self.both.key)

    def told(self) -> dict[str, Any]:
        with self.http() as http:
            return http.get(f'/v1/targets/{self.target}/responses', params={'wait': 0}).json()

    def as_person(self, name: str, **how: Any) -> Any:
        page = self.browser.new_context(**how).new_page()
        page.goto(self.both.url + '/docket')
        page.get_by_label('Name', exact=True).fill(name)
        page.get_by_label('Password', exact=True).fill(PASSWORD)
        page.get_by_role('button', name='Sign in').click()
        return page

    def uploads(self) -> list[Any]:
        return self.both.eponine.state.store.uploads_of(self.question)


@pytest.fixture
def asked(both: Both, browser: Any) -> Iterator[Asked]:  # noqa: F811
    store = both.eponine.state.store
    ids = {name: store.add_person(name) for name in ('dana', 'kim')}
    for one in ids.values():
        store.set_password(one, PASSWORD)
        store.add_share(1, 'desk', '/shop', person_id=one, stakeholder=True)
    with httpx2.Client(base_url=both.url, headers=both.key) as http:
        target = http.post('/v1/targets', json={'tool': 'cc-docket', 'session': 's1', 'name': 'shop', 'cwd': '/shop',
                                                'root': '/shop', 'machine': 'desk'}).json()['target']
        question = http.post(f'/v1/targets/{target}/stakeholder-questions',
                             json={'title': 'What does the shop look like?', 'wantsFiles': True}).json()['id']
    yield Asked(both, target, question, browser, ids['dana'])


def add_file(page: Any, *files: dict[str, Any]) -> None:
    page.get_by_label('Files to add').set_input_files(list(files))


def test_a_file_is_let_in_sent_seen_and_passed_on(asked: Asked, page: Any) -> None:
    sign_in(page, asked.both)  # type: ignore[arg-type]
    expect(page.get_by_text('nobody may send you any yet')).to_be_visible()
    page.get_by_role('button', name='Let dana send files').click()
    expect(page.get_by_text('dana may send some')).to_be_visible()
    page.get_by_role('button', name='Send to stakeholders').click()

    dana = asked.as_person('dana')
    expect(dana.get_by_text('Only barry sees them')).to_be_visible()
    add_file(dana, PICTURE)
    expect(dana.get_by_role('button', name='Remove store.png')).to_be_visible()
    expect(dana.locator('.sent img')).to_be_visible()
    expect(dana.locator('.going')).to_have_count(0)

    kim = asked.as_person('kim')
    expect(kim.get_by_text("hasn't let you send files yet")).to_be_visible()
    expect(kim.get_by_text('store.png')).to_have_count(0)

    page.reload()
    passing = page.get_by_role('button', name='Pass the ticked files on to Claude')
    expect(passing).to_be_disabled()
    expect(page.locator('.sent img')).to_be_visible()
    assert not asked.told()['passedOn'], 'nothing goes by itself'
    page.get_by_label('Pass on store.png').check()
    passing.click()
    expect(page.get_by_text('Passed on to Claude')).to_be_visible()
    passed = asked.told()['passedOn']
    assert [one['name'] for one in passed[0]['files']] == ['store.png'] and passed[0]['files'][0]['person'] == 'dana'

    dana.once('dialog', lambda dialog: dialog.accept())
    dana.get_by_role('button', name='Remove store.png').click()
    expect(dana.locator('.sent')).to_have_count(0)


def out(asked: Asked) -> None:
    store = asked.both.eponine.state.store
    store.add_share(1, 'desk', '/shop', person_id=asked.dana, stakeholder=True, can_upload=True)
    key = 'dkc_owner'
    store.add_key(1, 'program', 'client', {'see', 'answer'}, key)
    httpx2.post(f'{asked.both.url}/v1/stakeholder-questions/{asked.question}/send', json={},
                headers={'Authorization': f'Bearer {key}'}).raise_for_status()


def test_what_stopped_halfway_goes_on_from_there(asked: Asked) -> None:
    out(asked)
    data = PNG + bytes(2 * digest.PIECE)
    big = {'name': 'store.png', 'mimeType': 'image/png', 'buffer': data}
    dana = asked.as_person('dana', viewport={'width': 390, 'height': 844}, has_touch=True)
    sent: list[str] = []
    dana.on('request', lambda one: sent.append(one.url.rsplit('/', 1)[1]) if '/pieces/' in one.url and one.method == 'PUT' else None)
    dana.route('**/pieces/2', lambda route: route.abort())
    expect(dana.get_by_role('button', name='Add files')).to_be_visible()
    add_file(dana, big)
    expect(dana.get_by_text('waiting for the connection')).to_be_visible()
    assert dana.evaluate('document.documentElement.scrollWidth <= innerWidth')
    dana.once('dialog', lambda dialog: dialog.accept())
    dana.reload()
    expect(dana.get_by_text('never finished')).to_be_visible()
    dana.unroute('**/pieces/2')
    sent.clear()
    add_file(dana, big)
    expect(dana.get_by_text('never finished')).to_have_count(0)
    expect(dana.get_by_role('button', name='Remove store.png')).to_be_visible()
    assert sent == ['2'], 'only what was missing'
    assert [bool(one['arrived_at']) for one in asked.uploads()] == [True]


def test_what_is_not_taken_is_said_and_the_rest_goes(asked: Asked) -> None:
    out(asked)
    dana = asked.as_person('dana')
    expect(dana.get_by_role('button', name='Add files')).to_be_visible()
    add_file(dana, {'name': 'all.zip', 'mimeType': 'application/zip', 'buffer': b'PK'},
             {'name': 'fake.png', 'mimeType': 'image/png', 'buffer': b'<html></html>'}, PICTURE)
    expect(dana.get_by_role('button', name='Remove store.png')).to_be_visible()
    expect(dana.get_by_text("all.zip: this kind of file isn't taken here")).to_be_visible()
    expect(dana.locator('.going .note.bad')).to_have_count(2)


def test_the_switch_under_sharing_ends_it(asked: Asked, page: Any) -> None:
    out(asked)
    with asked.http() as http:
        http.put(f'/v1/targets/{asked.target}/items', json={'items': [
            {'id': 'q1', 'kind': 'question', 'title': 'Tabs?', 'status': 'open', 'content': {}, 'meta': {}}]}).raise_for_status()
    dana = asked.as_person('dana')
    expect(dana.get_by_role('button', name='Add files')).to_be_visible()
    sign_in(page, asked.both)  # type: ignore[arg-type]
    page.locator('#project-chips').get_by_role('button', name='shop').click()
    page.get_by_role('button', name='Sharing').click()
    switch = page.get_by_label('dana may send files')
    expect(switch).to_be_checked()
    switch.uncheck()
    page.locator('.item-row', has_text='What does the shop look like?').click()
    expect(page.get_by_text('nobody may send you any yet')).to_be_visible()
    dana.reload()
    expect(dana.get_by_text("hasn't let you send files yet")).to_be_visible()
    expect(dana.get_by_role('button', name='Add files')).to_have_count(0)
