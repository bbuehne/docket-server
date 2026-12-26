"""Files shown to a project's stakeholders: they look, vote and change their
votes; its owner sees everyone's, passes some on and closes it. In a real
browser, each person in their own, with a real Eponine and a real Havresac."""

from __future__ import annotations

from typing import Any

import httpx2
import pytest

pytest.importorskip('playwright')

from playwright.sync_api import expect  # noqa: E402

from test_browser import PASSWORD  # noqa: E402
from test_browser_files import both, Both, described, sound, upload  # noqa: E402, F401
from test_browser_templates import picture  # noqa: E402
from test_browser_votes import opened  # noqa: E402

BUNDLE = 'd' * 32
COLOURS = {'Rust': (180, 83, 9), 'Teal': (15, 118, 110), 'Plum': (126, 34, 206), 'Sand': (214, 190, 150)}


class Shown:
    def __init__(self, both: Both, page: Any) -> None:  # noqa: F811
        self.both, self.browser = both, page.context.browser
        self.store = both.eponine.state.store
        for name in ('dana', 'kim'):
            person = self.store.add_person(name)
            self.store.set_password(person, PASSWORD)
            self.store.add_share(1, 'm', 'r', person_id=person, stakeholder=True)
        with self.http() as http:
            self.target = http.post('/v1/targets', json={'tool': 'cc-docket', 'session': 's1', 'name': 'covers', 'cwd': 'c',
                                                         'root': 'r', 'machine': 'm'}).json()['target']

    def http(self) -> httpx2.Client:
        return httpx2.Client(base_url=self.both.url, headers=self.both.key)

    def propose(self, made: list[tuple[dict[str, Any], bytes]], options: tuple[str, ...] = (), **asks: Any) -> int:
        upload(self.both, BUNDLE, made)
        items = [{name: one[name] for name in ('label', 'type', 'size', 'digest')} for one, _ in made if one['type'] != 'text/html']
        with self.http() as http:
            answer = http.post(f'/v1/targets/{self.target}/stakeholder-questions', json={
                'title': 'Which cover?', 'context': 'For the box.', 'options': list(options),
                'files': {'bundle': BUNDLE, 'digest': 'sha256-4mib', 'items': items, **asks}})
        assert answer.status_code == 200, answer.text
        return answer.json()['id']

    def pictures(self, *names: str) -> list[tuple[dict[str, Any], bytes]]:
        return [(described(name, 'image/png', data), data) for name in names for data in [picture(*COLOURS[name])]]

    def person(self, name: str) -> Any:
        """A browser of their own, signed in."""
        page = self.browser.new_context(viewport={'width': 1280, 'height': 900}).new_page()
        page.set_default_timeout(8000)
        page.goto(self.both.url + '/docket')
        page.get_by_label('Name', exact=True).fill(name)
        page.get_by_label('Password', exact=True).fill(PASSWORD)
        page.get_by_role('button', name='Sign in').click()
        page.locator('.stakeholder-q').first.wait_for()
        return page

    def told(self) -> dict[str, Any]:
        with self.http() as http:
            return http.get(f'/v1/targets/{self.target}/responses', params={'wait': 0}).json()


@pytest.fixture
def shown(both: Both, page: Any) -> Shown:  # noqa: F811
    return Shown(both, page)


def file_of(page: Any, name: str) -> Any:
    return page.locator('.file').filter(has=page.locator('.file-name', has_text=name))


def test_a_vote_from_draft_to_closed(shown: Shown, tmp_path: Any) -> None:
    question = shown.propose(shown.pictures(*COLOURS), ('None of these',), vote='one', comments=True)
    barry = shown.person('barry')
    look = opened(barry, 'Look at the files')
    expect(look.locator('.file img')).to_have_count(4)
    assert look.locator('.pick').count() == 0, 'it is for them to vote'
    look.close()
    barry.get_by_role('button', name='Send to stakeholders').click()
    barry.get_by_text('0 of 2 answered · not opened yet by dana, kim').wait_for()

    dana = shown.person('dana')
    assert dana.locator('.file img').count() == 0, 'four are on a page of their own'
    expect(barry.get_by_text('not opened yet by dana, kim')).to_be_visible()
    tab = opened(dana, 'Open the 4 pictures to vote')
    barry.get_by_text('opened by dana · not opened yet by kim').wait_for()
    expect(tab.get_by_role('button', name='Send to barry')).to_be_disabled()
    file_of(tab, 'Teal').get_by_role('button', name='Choose this one').click()
    tab.get_by_label('Comment on Rust').fill('Too orange')
    tab.reload()
    expect(tab.get_by_label('Comment on Rust')).to_have_value('Too orange')
    tab.screenshot(path=str(tmp_path / 'voting.png'), full_page=True)
    tab.get_by_role('button', name='Send to barry').click()
    tab.get_by_text('This is what you sent. You can change it until barry closes the question.').wait_for()
    expect(tab.get_by_role('button', name='Change my answer')).to_be_disabled()

    kim = shown.person('kim')
    theirs = opened(kim, 'Open the 4 pictures to vote')
    assert theirs.get_by_text('dana').count() == 0 and theirs.get_by_text('Too orange').count() == 0, "only one's own vote"
    theirs.get_by_role('button', name='None of these').click()
    theirs.get_by_role('button', name='Send to barry').click()
    theirs.get_by_text('This is what you sent.').wait_for()

    barry.locator('.stakeholder-q', has_text='2 of 2 answered').wait_for()
    all_of_it = opened(barry, 'Look at the files')
    expect(all_of_it.get_by_text('None of these: 1 chose this')).to_be_visible()
    expect(file_of(all_of_it, 'Teal').locator('.gathered')).to_have_text('1 chose thisdana')
    expect(file_of(all_of_it, 'Rust').locator('.gathered')).to_have_text('0 chose thisdana: Too orange')
    all_of_it.get_by_label('A note to go with what you pass on').fill('Dana is right')
    all_of_it.get_by_label('Pass on what dana said').check()
    all_of_it.get_by_role('button', name='Pass what you ticked on to Claude').click()
    all_of_it.get_by_text('Passed on to Claude').wait_for()
    all_of_it.screenshot(path=str(tmp_path / 'gathered.png'), full_page=True)
    [passed] = shown.told()['passedOn']
    assert passed['words'] == [{'person': 'dana', 'text': 'Chose: Teal\nAbout Rust: Too orange'}]
    assert passed['note'] == 'Dana is right' and passed['question'] == question
    assert shown.told()['decisions'] == []

    # Dana comes back to it, and changes their mind.
    file_of(tab, 'Plum').get_by_role('button', name='Choose this one').click()
    tab.get_by_text('The change is not sent until you press the button.').wait_for()
    tab.get_by_role('button', name='Change my answer').click()
    expect(file_of(all_of_it, 'Plum').locator('.gathered')).to_have_text('1 chose thisdana')
    expect(all_of_it.get_by_text('Passed on to Claude')).to_have_count(0)

    all_of_it.get_by_role('button', name='Write down the votes as they stand').click()
    own = all_of_it.get_by_label('Your decision, in your own words')
    expect(own).to_have_value('Votes, 2 of 2 answered:\nRust: 0\nTeal: 0\nPlum: 1\nSand: 0\nNone of these: 1')
    own.fill('Plum it is')
    all_of_it.get_by_role('button', name='Decide and close').click()
    all_of_it.get_by_text('Decided: Plum it is').wait_for()
    assert shown.told()['decisions'][0]['decision'] == 'Plum it is'
    tab.get_by_text('Decided: Plum it is').wait_for()
    expect(tab.locator('.file img')).to_have_count(4)
    assert tab.locator('.pick').count() == 0 and tab.get_by_role('button', name='Change my answer').count() == 0


def test_a_few_recordings_are_voted_on_where_they_are(shown: Shown) -> None:
    made = [(described(name, 'audio/wav', data), data) for name in ('Voice 1', 'Voice 2') for data in [sound(5)]]
    question = shown.propose(made, vote='each', comments=True)
    shown.store.edit_stakeholder_question(question, addressees=[2, 3])
    shown.store.send_stakeholder_question(question, 1)
    dana = shown.person('dana')
    expect(dana.locator('.file audio')).to_have_count(2)
    file_of(dana, 'Voice 1').get_by_role('button', name='Yes').click()
    file_of(dana, 'Voice 2').get_by_role('button', name='No').click()
    dana.get_by_label('Comment on Voice 2').fill('Too fast')
    dana.get_by_role('button', name='Send to barry').click()
    dana.get_by_text('This is what you sent.').wait_for()
    barry = shown.person('barry')
    expect(file_of(barry, 'Voice 2').locator('.gathered')).to_have_text('0 yes, 1 nodana: no: Too fast')
    expect(barry.get_by_text('opened by dana')).to_be_visible()


def test_files_only_to_look_at_go_with_an_ordinary_answer(shown: Shown) -> None:
    question = shown.propose(shown.pictures('Rust'), ('Yes', 'No'))
    shown.store.edit_stakeholder_question(question, addressees=[2, 3])
    shown.store.send_stakeholder_question(question, 1)
    dana = shown.person('dana')
    expect(dana.locator('.file img')).to_have_count(1)
    dana.get_by_role('button', name='Yes', exact=True).click()
    dana.get_by_role('button', name='Send my answer').click()
    dana.get_by_text('Your answer: Yes').wait_for()


def test_a_notification_leads_to_the_page_with_the_vote(shown: Shown) -> None:
    question = shown.propose(shown.pictures(*COLOURS), vote='one')
    shown.store.edit_stakeholder_question(question, addressees=[2, 3])
    shown.store.send_stakeholder_question(question, 1)
    dana = shown.person('dana')
    dana.goto(f'{shown.both.url}/docket#s{question}')
    dana.reload()
    dana.locator('[data-at="alone"] main .file img').first.wait_for()
    assert dana.url.endswith(f'?vote=s/{question}') or dana.url.endswith(f'?vote=s%2F{question}')
    dana.set_viewport_size({'width': 360, 'height': 800})
    assert dana.evaluate('document.documentElement.scrollWidth') <= 360


def test_a_tools_page_is_shown_to_them_too(shown: Shown) -> None:
    html = (b'<!doctype html><p id="out"></p><script>addEventListener("message", event => { if (event.data.type === "docket:show")'
            b' out.textContent = event.data.files.map(one => one.label).join(); })</script>')
    question = shown.propose([*shown.pictures('Rust', 'Teal'), (described('Page', 'text/html', html), html)], vote='one',
                             page={'size': len(html), 'digest': described('Page', 'text/html', html)['digest']})
    shown.store.edit_stakeholder_question(question, addressees=[2, 3])
    shown.store.send_stakeholder_question(question, 1)
    tab = opened(shown.person('dana'), 'Open the page to vote')
    expect(tab.frame_locator('.made iframe').locator('#out')).to_have_text('Rust,Teal')
    file_of(tab, 'Teal').get_by_role('button', name='Choose this one').click()
    tab.get_by_role('button', name='Send to barry').click()
    tab.get_by_text('This is what you sent.').wait_for()
    expect(tab.frame_locator('.made iframe').locator('#out')).to_have_text('Rust,Teal')


def test_a_draft_says_whom_it_goes_to_and_a_stakeholder_is_added_there(shown: Shown, tmp_path: Any) -> None:
    for share in shown.store.shares_given(1):
        shown.store.remove_share(share['id'], by=1)
    shown.propose(shown.pictures('Rust', 'Teal'), vote='one')
    barry = shown.person('barry')
    draft = barry.locator('.stakeholder-q')
    draft.get_by_text('Nobody would get this yet: the project has no stakeholders.').wait_for()
    barry.screenshot(path=str(tmp_path / 'nobody.png'), full_page=True)
    draft.get_by_label('What they need to know').fill('For the lid')
    adding = draft.get_by_label('Stakeholder to add')
    adding.fill('nobody-here')
    draft.get_by_role('button', name='Add', exact=True).click()
    draft.get_by_text('no person named nobody-here on this server').wait_for()
    expect(adding).to_have_value('nobody-here')
    adding.fill('dana')
    adding.press('Enter')
    draft.get_by_text('Goes to dana.').wait_for()
    expect(draft.get_by_text('no person named')).to_have_count(0)
    expect(draft.get_by_label('What they need to know')).to_have_value('For the lid')
    [share] = shown.store.shares_given(1)
    assert share['stakeholder'] and not share['can_answer'] and not share['straight_through']

    draft.get_by_text('Add a stakeholder').click()
    adding.fill('kim')
    draft.get_by_role('button', name='Add', exact=True).click()
    draft.get_by_text('Goes to dana and kim.').wait_for()
    whom = draft.get_by_label('For (names, or empty for all)')
    whom.press_sequentially('kim, sam')
    draft.get_by_text('sam is not a stakeholder of this project. It has dana and kim.').wait_for()
    whom.fill('kim')
    draft.get_by_text('Goes to kim.').wait_for()
    barry.screenshot(path=str(tmp_path / 'somebody.png'), full_page=True)
    draft.get_by_role('button', name='Send to stakeholders').click()
    draft.get_by_text('0 of 1 answered · not opened yet by kim').wait_for()


def test_a_draft_counts_a_teams_members_but_not_its_owner(shown: Shown) -> None:
    for share in shown.store.shares_given(1):
        shown.store.remove_share(share['id'], by=1)
    team = shown.store.add_team('design')
    shown.store.set_member(team, 1, True)
    shown.store.set_member(team, 2, False)
    shown.store.add_share(1, 'm', 'r', team_id=team, stakeholder=True)
    shown.propose(shown.pictures('Rust', 'Teal'), vote='one')
    barry = shown.person('barry')
    barry.get_by_text('Goes to dana.').wait_for()
