"""The docket page's list and its orders, and what a row and an opened item offer."""

from __future__ import annotations

import httpx2
import pytest

pytest.importorskip('playwright')

from playwright.sync_api import expect  # noqa: E402

from test_browser import Live, live, question, settings, sign_in, take  # noqa: E402, F401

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
    return page.locator('#sessions .row-title').all_inner_texts()


def test_the_list_says_what_waiting_costs_until_told_otherwise(page, live: Live) -> None:  # noqa: F811
    several(live)
    sign_in(page, live)
    page.locator('.item-row').first.wait_for()
    headings = lambda: page.locator('.section h2').all_inner_texts()  # noqa: E731
    assert titles(page) == ['Stuck', 'Middle', 'Important', 'Pair one', 'Pair two', 'Newest', 'No time', 'Oldest', 'Put off']
    assert headings() == ['Claude has stopped', 'Holding some work up', 'When you have a minute', 'Set aside (1)']
    expect(page.locator('.item-row', has_text='Newest').locator('.where-from')).to_have_text('birch')
    # What holds Claude up is open already, and the rail counts what waits: not what was put off.
    expect(page.locator('.item .title')).to_have_text('Stuck')
    expect(page.get_by_role('button', name='Everything')).to_contain_text('8')
    expect(page.locator('.project-chip', has_text='birch')).to_contain_text('3')

    order = page.get_by_label('Order of the list')
    order.select_option('newest')
    newest = ['Newest', 'Pair one', 'Pair two', 'Important', 'Middle', 'Stuck', 'Oldest', 'No time', 'Put off']
    assert titles(page) == newest
    order.select_option('project')
    assert titles(page) == ['Pair one', 'Pair two', 'Middle', 'No time', 'Oldest', 'Important', 'Stuck', 'Newest', 'Put off']
    assert headings() == ['atlas', 'birch', 'Set aside (1)']
    order.select_option('newest')
    page.reload()
    page.locator('.item-row').first.wait_for()
    assert titles(page) == newest, 'the browser remembers'

    # A project's own page is an address.
    page.goto(live.url + '/docket?project=m|/work/birch')
    page.locator('.item-row').first.wait_for()
    assert titles(page) == ['Newest', 'Important', 'Stuck', 'Put off']
    page.get_by_role('button', name='Tasks').click()
    page.get_by_text('Nothing matches.').wait_for()
    page.get_by_role('button', name='Show everything').click()
    assert titles(page) == newest


def test_sessions_of_one_project_are_told_apart(page, live: Live) -> None:  # noqa: F811
    put(live, 's1', '/work/atlas', asked('q1', 'From the first', 3), name='writer')
    put(live, 's2', '/work/atlas', asked('q1', 'From the second', 2), name='reviewer')
    sign_in(page, live)
    expect(page.locator('.item-row', has_text='From the first').locator('.row-from')).to_contain_text('writer')
    expect(page.locator('.item-row', has_text='From the second').locator('.row-from')).to_contain_text('reviewer')


def test_what_claude_would_pick_is_marked_and_can_be_used(page, live: Live) -> None:  # noqa: F811
    target = put(live, 's1', '/work/atlas', asked('q1', 'Which name?', 1, recommend='Neither: call it Fern', because='It is short.'),
                 asked('q2', 'Tabs?', 2, recommend='Tabs'), asked('q3', 'Gone past', 3, assumption='Spaces'))
    sign_in(page, live)
    page.locator('.item-row', has_text='Tabs?').click()
    expect(page.locator('.option')).to_have_count(2)
    expect(page.locator('.option.recommended')).to_contain_text("Tabs")
    expect(page.locator('.option.recommended')).to_contain_text("Claude's pick.")
    # One in its own words stands beside the options, and goes as words.
    page.locator('.item-row', has_text='Which name?').click()
    expect(page.locator('.option')).to_have_count(3)
    expect(page.locator('.option.recommended')).to_contain_text('It is short.')
    page.locator('.option.recommended').click()
    page.locator('.item-row', has_text='You: Neither: call it Fern').wait_for()
    body = take(live, target)[0]['body']
    assert (body['text'], body['choices']) == ('Neither: call it Fern', [])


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


def test_everything_fits_a_small_phone(page, live: Live, tmp_path) -> None:  # noqa: F811
    several(live)
    put(live, 's3', '/work/cedar', asked('q1', 'Long', 0, recommend='word ' * 60, ifUnanswered='blocked'))
    page.set_viewport_size({'width': 320, 'height': 800})
    sign_in(page, live)
    fits = lambda: page.evaluate('document.documentElement.scrollWidth') <= 320  # noqa: E731
    page.locator('.item').wait_for()
    assert fits()
    # Nor in the first moment of a question coming up.
    assert page.evaluate("""() => { const card = document.querySelector('.item'); card.classList.remove('came-up'); card.offsetWidth;
        card.classList.add('came-up'); const [moving] = card.getAnimations(); moving.pause(); moving.currentTime = 0;
        const wide = document.documentElement.scrollWidth; moving.finish(); return wide; }""") <= 320
    page.screenshot(path=str(tmp_path / 'one.png'))
    page.get_by_role('button', name='See all').click()
    page.locator('.item-row').first.wait_for()
    assert fits()
    page.get_by_label('Order of the list').select_option('newest')
    assert titles(page)[:2] == ['Long', 'Newest']
    page.screenshot(path=str(tmp_path / 'all.png'))
    settings(page)
    assert fits()
