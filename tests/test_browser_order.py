"""The docket page's three orders, and what a row and an opened item offer."""

from __future__ import annotations

import httpx2
import pytest

pytest.importorskip('playwright')

from playwright.sync_api import expect  # noqa: E402

from test_browser import Live, live, question, sign_in, take  # noqa: E402, F401

NOW = 1_770_000_000_000
MINUTE = 60_000


def put(live: Live, session: str, root: str, *items: dict, name: str = '') -> str:  # noqa: F811
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        target = http.post('/v1/targets', json={'tool': 'cc-docket', 'session': session, 'name': name or session,
                                                'cwd': root, 'root': root, 'machine': 'm'}).json()['target']
        http.put(f'/v1/targets/{target}/items', json={'items': list(items)}).raise_for_status()
    return target


def asked(item_id: str, title: str, ago: int | None, **meta: object) -> dict:
    status = 'assumed' if 'assumption' in meta else 'open'
    when = {} if ago is None else {'askedAt': NOW - ago * MINUTE}
    return {**question(item_id, title), 'status': status, 'meta': {**when, **meta}}


def several(live: Live) -> None:  # noqa: F811
    put(live, 's1', '/work/atlas', asked('q1', 'Oldest', 90, priority='low'), asked('q2', 'No time', None),
        asked('q3', 'Pair one', 50, group='pair'), asked('q4', 'Middle', 30, ifUnanswered='wait'),
        asked('q5', 'Pair two', 5, group='pair'))
    put(live, 's2', '/work/birch', asked('q1', 'Newest', 1), asked('q2', 'Stuck', 70, ifUnanswered='blocked'),
        asked('q3', 'Important', 20, priority='high'), asked('q4', 'Put off', 2, isDeferred=True))


def titles(page) -> list[str]:
    return page.locator('#sessions .row-title').evaluate_all('all => all.map(one => one.lastChild.textContent)')


def test_the_list_is_newest_first_across_projects_until_told_otherwise(page, live: Live) -> None:  # noqa: F811
    several(live)
    sign_in(page, live)
    page.locator('.item-row').first.wait_for()
    newest = ['Newest', 'Put off', 'Pair one', 'Pair two', 'Important', 'Middle', 'Stuck', 'Oldest', 'No time']
    assert titles(page) == newest
    expect(page.locator('.item-row', has_text='Newest').locator('.project-pill')).to_have_text('birch')
    expect(page.locator('#shown')).to_have_text('9 questions')

    page.get_by_role('button', name='By urgency').click()
    assert titles(page) == ['Stuck', 'Middle', 'Important', 'Pair one', 'Pair two', 'Newest', 'No time', 'Oldest', 'Put off']
    assert page.locator('.urgency').all_inner_texts() == ['Blocked', 'Waiting', 'When you can', 'Set aside']

    page.get_by_role('button', name='By project').click()
    assert titles(page) == ['Oldest', 'No time', 'Pair one', 'Pair two', 'Middle', 'Newest', 'Stuck', 'Important', 'Put off']
    page.reload()
    page.locator('.project-banner').first.wait_for()
    page.get_by_role('button', name='Newest', exact=True).click()
    assert titles(page) == newest

    # An open one still says whose it is.
    page.locator('.item-row', has_text='Stuck').click()
    expect(page.locator('.placed', has_text='Stuck').locator('.project-pill')).to_have_text('birch')
    # On its project's own page there is no need to.
    page.goto(live.url + '/docket?project=m|/work/birch')
    page.locator('.item-row').first.wait_for()
    expect(page.locator('#sessions .project-pill')).to_have_count(0)
    assert titles(page) == ['Newest', 'Put off', 'Important', 'Stuck']


def test_sessions_of_one_project_are_told_apart(page, live: Live) -> None:  # noqa: F811
    put(live, 's1', '/work/atlas', asked('q1', 'From the first', 3), name='writer')
    put(live, 's2', '/work/atlas', asked('q1', 'From the second', 2), name='reviewer')
    sign_in(page, live)
    expect(page.locator('.item-row', has_text='From the first').locator('.from')).to_contain_text('writer')
    expect(page.locator('.item-row', has_text='From the second').locator('.from')).to_contain_text('reviewer')


def test_a_row_says_what_claude_would_pick_and_it_can_be_used(page, live: Live) -> None:  # noqa: F811
    target = put(live, 's1', '/work/atlas', asked('q1', 'Which name?', 1, recommend='Neither: call it Fern'),
                 asked('q2', 'Tabs?', 2, recommend='Tabs'), asked('q3', 'Gone past', 3, assumption='Spaces'))
    sign_in(page, live)
    expect(page.locator('.item-row', has_text='Which name?')).to_contain_text('Claude would pick: Neither: call it Fern')
    expect(page.locator('#shown')).to_have_text('2 questions · 1 hidden by filters')
    page.locator('.item-row', has_text='Tabs?').click()
    expect(page.get_by_role('button', name='Use what Claude would pick')).to_have_count(0)
    page.locator('.item-row', has_text='Which name?').click()
    page.get_by_role('button', name='Use what Claude would pick').click()
    page.get_by_text('You: Neither: call it Fern').wait_for()
    assert take(live, target)[0]['body']['text'] == 'Neither: call it Fern'


def test_addresses_are_links_and_commands_can_be_copied(page, live: Live) -> None:  # noqa: F811
    context = '\n'.join([
        'See (https://example.com/a_(b)), or https://good.example@bad.example/x and `main`.',
        'Run `git push -u origin main` then javascript:alert(1) <b>bold</b>',
        '```', 'one', 'two', '```', 'After.'])
    item = asked('q1', 'Links', 1)
    item['content'] = {'context': context, 'options': ['Yes']}
    put(live, 's1', '/work/atlas', item, {'id': 't1', 'kind': 'task', 'title': 'Do it', 'status': 'open', 'meta': {},
                                          'content': {'steps': ['Open https://example.com/x.', 'Type `ls -a`']}})
    page.context.grant_permissions(['clipboard-read', 'clipboard-write'], origin=live.url)
    sign_in(page, live)
    page.locator('.item-row', has_text='Links').click()
    card = page.locator('.item', has_text='Links')
    assert card.locator('a').evaluate_all('all => all.map(a => [a.href, a.textContent, a.rel])') == [
        ['https://example.com/a_(b)', 'https://example.com/a_(b)', 'noopener noreferrer']]
    assert card.locator('b').count() == 0
    copied = lambda: page.evaluate('navigator.clipboard.readText()').replace('\r\n', '\n')  # noqa: E731
    expect(card.locator('.copy')).to_have_count(2)
    card.get_by_role('button', name='Copy git push -u origin main').click()
    expect(card.locator('.copy').first).to_have_text('Copied')
    assert copied() == 'git push -u origin main'
    card.locator('.code-block .copy').click()
    expect(card.locator('.code-block .copy')).to_have_text('Copied')
    assert copied() == 'one\ntwo'
    page.locator('.item-row', has_text='Do it').click()
    steps = page.locator('.steps')
    expect(steps.get_by_role('link')).to_have_attribute('href', 'https://example.com/x')
    expect(steps.get_by_role('button', name='Copy ls -a')).to_be_visible()


def test_the_orders_fit_a_phone(page, live: Live, tmp_path) -> None:  # noqa: F811
    several(live)
    put(live, 's3', '/work/cedar', asked('q1', 'Long', 0, recommend='word ' * 60))
    page.set_viewport_size({'width': 320, 'height': 800})
    sign_in(page, live)
    for order in ('Newest', 'By urgency', 'By project'):
        page.get_by_role('button', name=order, exact=True).click()
        page.locator('.item-row').first.wait_for()
        assert page.evaluate('document.documentElement.scrollWidth') <= 320, order
        page.screenshot(path=str(tmp_path / f'{order}.png'))
