"""Voting and commenting on the files a question came with, in a real browser
with a real Eponine and a real Havresac."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx2
import pytest

pytest.importorskip('playwright')

from playwright.sync_api import expect  # noqa: E402

from eponine.signing import asked_digest, verifies  # noqa: E402
from test_browser import sign_in  # noqa: E402
from test_browser_files import both, Both, described, PNG, sound, upload  # noqa: E402, F401

BUNDLE = 'v' * 32


def ask(both: Both, labels: list[str], options: list[str] | None = None, pictures: bool = False,  # noqa: F811
        title: str = 'Which voice?', bundle: str = BUNDLE, isMulti: bool = False, **files: Any) -> tuple[str, dict[str, Any]]:
    data, kind = (PNG, 'image/png') if pictures else (sound(5), 'audio/wav')
    made = [described(label, kind, data) for label in labels]
    upload(both, bundle, [(one, data) for one in made])
    item = {'id': 'q1', 'kind': 'question', 'title': title, 'status': 'open', 'meta': {}, 'content': {
        'options': options or [], **({'isMulti': True} if isMulti else {}), 'files': {'bundle': bundle, 'digest': 'sha256-4mib', 'items': [
            {name: one[name] for name in ('label', 'type', 'size', 'digest')} for one in made], **files}}}
    with httpx2.Client(base_url=both.url, headers=both.key) as http:
        target = http.post('/v1/targets', json={'tool': 'cc-docket', 'session': 's1', 'name': 'voices', 'cwd': 'c',
                                                'root': 'r', 'machine': 'm'}).json()['target']
        http.put(f'/v1/targets/{target}/items', json={'items': [item]}).raise_for_status()
    return target, item


def opened(page: Any, link: str) -> Any:
    """The tab that a link opens."""
    with page.context.expect_page() as made:
        page.get_by_role('link', name=link).click()
    made.value.wait_for_url(re.compile(r'\?vote='))
    return made.value


def answers(both: Both, target: str) -> list[dict[str, Any]]:  # noqa: F811
    with httpx2.Client(base_url=both.url, headers=both.key) as http:
        return http.get(f'/v1/targets/{target}/responses', params={'wait': 0}).json()['responses']


def test_choosing_one_inside_the_question_reaches_the_session_signed(both: Both, page: Any) -> None:  # noqa: F811
    target, item = ask(both, ['Voice 1', 'Voice 2'], ['Voice 1', 'Voice 2', 'Neither'], vote='one', comments=True)
    sign_in(page, both)
    page.locator('.item-row').click()
    page.locator('.files audio').nth(1).wait_for()
    assert page.locator('.option').count() == 0, 'a file is chosen beside its player, not in a second list'
    send = page.get_by_role('button', name='Send to Claude')
    expect(send).to_be_disabled()

    page.locator('.file', has_text='Voice 1').get_by_role('button', name='Choose this one').click()
    page.locator('.file', has_text='Voice 2').get_by_role('button', name='Choose this one').click()
    expect(page.locator('.pick[aria-pressed="true"]')).to_have_count(1)
    page.get_by_label('Comment on Voice 1').fill('Too bright')
    page.get_by_label('Comment on Voice 2').fill('Warmer.\nSlow it a little.')
    expect(page.get_by_text('You chose Voice 2, 2 comments. Nothing is sent until you press Send.')).to_be_visible()
    assert answers(both, target) == []
    send.click()
    page.get_by_text('You: Voice 2').wait_for()
    expect(send).to_have_count(0)

    [answer] = answers(both, target)
    assert answer['body']['choices'] == ['Voice 2']
    assert answer['body']['text'] == 'About Voice 1: Too bright\nAbout Voice 2: Warmer.\nSlow it a little.'
    assert verifies(answer['signerKey'], answer['signed'], answer['signature']['value'])
    assert json.loads(answer['signed'])['asked'] == asked_digest(item), 'the files and the vote asked for are signed over too'


def test_more_files_have_a_page_of_their_own_that_keeps_what_is_not_sent(both: Both, page: Any) -> None:  # noqa: F811
    target, _ = ask(both, ['Title', 'Map', 'Inventory', 'Shop'], pictures=True, title='Which screens?', vote='each', comments=True)
    sign_in(page, both)
    page.locator('.item-row').click()
    expect(page.get_by_text('The 4 pictures are on a page of their own, to keep this list short. '
                            'There you can say yes or no to each and comment on each.')).to_be_visible()
    assert page.locator('.files').count() == 0
    docket = page
    page = opened(page, 'Open the 4 pictures to vote')
    expect(page).to_have_title('Which screens?')
    expect(page.locator('#filters')).to_be_hidden()
    page.locator('.file', has_text='Title').get_by_role('button', name='Yes').click()
    page.locator('.file', has_text='Map').get_by_role('button', name='No', exact=True).click()
    page.get_by_label('Comment on Map').fill('Labels too small')
    page.get_by_label('About all of them').fill('Nearly there')

    # Reloaded, and with the server away for a moment, nothing written is lost.
    page.reload()
    expect(page.get_by_label('Comment on Map')).to_have_value('Labels too small')
    page.route('**/v1/targets*', lambda route: route.abort())
    page.reload()
    page.get_by_text('Could not reach the server').wait_for()
    page.unroute('**/v1/targets*')
    page.reload()
    expect(page.get_by_text('1 yes, 1 no, 2 without a vote, 1 comment.')).to_be_visible()

    expect(docket.locator('#filters')).to_be_visible()
    page.get_by_role('button', name='Send to Claude').click()
    page.get_by_text('Waiting for the session to take it').wait_for()
    [answer] = answers(both, target)
    assert answer['body']['text'] == ('Title: yes\nMap: no. Labels too small\nInventory: no vote\nShop: no vote\n'
                                      'About all of them: Nearly there')
    assert page.evaluate("JSON.parse(localStorage.getItem('docket.votes')).drafts") == []
    page.get_by_role('button', name='Back to the docket').click()
    expect(page.locator('#filters')).to_be_visible()
    expect(page.get_by_role('link', name='Open the 4 pictures')).to_be_visible()
    expect(page).not_to_have_title('Which screens?')


def test_a_link_opens_the_voting_page_and_back_does_not_return_to_it(both: Both, page: Any) -> None:  # noqa: F811
    target, _ = ask(both, ['A', 'B', 'C', 'D'], ['A', 'None'], vote='one')
    sign_in(page, both)
    page.locator('.item-row').wait_for()
    page.goto(f'{both.url}/docket#i/{target}/q1')
    page.get_by_role('button', name='Back to the docket').wait_for()
    assert page.locator('.vote textarea').count() == 0, 'comments were not asked for'
    page.get_by_role('button', name='None', exact=True).click()
    page.get_by_role('button', name='Send to Claude').click()
    page.get_by_text('You: None').wait_for()
    assert answers(both, target)[0]['body']['choices'] == ['None']
    page.get_by_role('button', name='Back to the docket').click()
    expect(page.locator('#filters')).to_be_visible()
    page.goto(f'{both.url}/docket?vote={target}/q99')
    page.get_by_text('This has been answered, or is no longer waiting.').wait_for()


def test_what_is_too_long_is_said_and_signing_out_keeps_nothing(both: Both, page: Any) -> None:  # noqa: F811
    ask(both, ['Same', 'Same'], ['Same'], vote='one', comments=True)
    sign_in(page, both)
    page.locator('.item-row').click()
    page.get_by_role('button', name='Choose this one').last.click()
    page.get_by_label('Comment on Same').first.fill('x' * 4001)
    page.get_by_text('Too long to send').wait_for()
    expect(page.get_by_role('button', name='Send to Claude')).to_be_disabled()
    page.get_by_role('button', name='Sign out').click()
    page.get_by_text('Signed out.').wait_for()
    assert page.evaluate("localStorage.getItem('docket.votes')") is None
    assert page.locator('textarea').count() == 0


def test_two_files_of_one_name_are_told_apart(both: Both, page: Any) -> None:  # noqa: F811
    target, _ = ask(both, ['Same', 'Same'], ['Same'], vote='one')
    sign_in(page, both)
    page.locator('.item-row').click()
    page.get_by_role('button', name='Choose this one').last.click()
    page.get_by_role('button', name='Send to Claude').click()
    page.get_by_text('Waiting for the session to take it').wait_for()
    [answer] = answers(both, target)
    assert (answer['body']['choices'], answer['body']['text']) == ([], 'Chose: Same (file 2)')


def test_voting_fits_a_phone(both: Both, page: Any, tmp_path: Path) -> None:  # noqa: F811
    ask(both, ['Voice 1', 'Voice 2', 'Voice 3', 'A_very_long_unbroken_name_' * 4], vote='one', comments=True)
    page.set_viewport_size({'width': 360, 'height': 800})
    sign_in(page, both)
    page.locator('.item-row').click()
    page.get_by_role('link', name='Open the 4 recordings to vote').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth') <= 360
    page.screenshot(path=str(tmp_path / 'list.png'), full_page=True)
    page = opened(page, 'Open the 4 recordings to vote')
    page.set_viewport_size({'width': 360, 'height': 800})
    page.locator('.files audio').nth(3).wait_for()
    page.get_by_role('button', name='Choose this one').first.click()
    assert page.evaluate('document.documentElement.scrollWidth') <= 360
    page.screenshot(path=str(tmp_path / 'vote.png'), full_page=True)


@pytest.mark.parametrize('several', [False, True])
def test_a_question_with_comments_but_no_vote_keeps_its_options(both: Both, page: Any, several: bool) -> None:  # noqa: F811
    target, _ = ask(both, ['Cover'], ['Publish', 'Wait', 'Ask Dana'], pictures=True, title='Publish it?',
                    comments=True, isMulti=several)
    sign_in(page, both)
    page.locator('.item-row').click()
    page.get_by_role('button', name='Wait', exact=True).click()
    page.get_by_role('button', name='Publish', exact=True).click()
    page.get_by_label('Comment on Cover').fill('Crop the left edge')
    chosen = ['Publish', 'Wait'] if several else ['Publish']
    expect(page.get_by_text(f"You chose {', '.join(chosen)}, 1 comment.")).to_be_visible()
    page.get_by_role('button', name='Send to Claude').click()
    page.get_by_text('Waiting for the session to take it').wait_for()
    [answer] = answers(both, target)
    assert (answer['body']['choices'], answer['body']['text']) == (chosen, 'About Cover: Crop the left edge')


def test_an_option_that_cannot_be_sent_says_so_and_keeps_the_comments(both: Both, page: Any) -> None:  # noqa: F811
    target, _ = ask(both, ['Cover'], ['y' * 301], pictures=True, comments=True)
    sign_in(page, both)
    page.locator('.item-row').click()
    page.get_by_role('button', name='yyy').click()
    page.get_by_label('Comment on Cover').fill('Fine')
    page.get_by_role('button', name='Send to Claude').click()
    page.get_by_text("That option can't be sent as a choice").wait_for()
    expect(page.get_by_label('Comment on Cover')).to_have_value('Fine')
    assert answers(both, target) == []
