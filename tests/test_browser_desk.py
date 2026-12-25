"""The docket page as a desk on a computer, and one question at a time on a
phone: moving through what waits, and an answer that can be undone."""

import re

import httpx2
import pytest

pytest.importorskip('playwright')
from playwright.sync_api import expect  # noqa: E402

from test_browser import Live, PASSWORD, live, note, option, question, queue, settings, take  # noqa: E402, F401

PHONE = {'width': 390, 'height': 844}


def enter(page, live: Live) -> None:  # noqa: F811
    """Signed in, with answers held as they are for anyone who changed nothing."""
    page.set_default_timeout(8000)
    page.goto(live.url + '/docket')
    page.get_by_label('Name', exact=True).fill('barry')
    page.get_by_label('Password', exact=True).fill(PASSWORD)
    page.get_by_role('button', name='Sign in').click()
    page.locator('#link', has_text='Live').wait_for(state='attached')


def row(page, title: str):
    return page.locator('.item-row', has_text=title)


def title(page):
    return page.locator('.item .title')


def given(live: Live, target: str) -> list[tuple]:  # noqa: F811
    return [(one['item'], one['body'].get('choices'), one['body'].get('text')) for one in take(live, target)]


def settle(page) -> None:
    """Past the moment in which a press could be the end of a double one."""
    page.wait_for_timeout(350)


def test_an_answer_can_be_undone_before_it_goes(page, live: Live) -> None:  # noqa: F811
    target = queue(live, question('q1', 'Tabs or spaces?'), question('q2', 'Which port?'))
    enter(page, live)
    row(page, 'Tabs or spaces?').click()
    page.get_by_label('Your answer').fill('Both, in turn')
    page.get_by_role('button', name='Send', exact=False).first.click()
    # The next one comes up at once; what was given can be taken back.
    expect(title(page)).to_have_text('Which port?')
    expect(page.locator('#toast')).to_contain_text('q1: Both, in turn')
    assert take(live, target) == [], 'nothing has gone yet'
    page.get_by_role('button', name='Undo').click()
    expect(title(page)).to_have_text('Tabs or spaces?')
    expect(page.get_by_label('Your answer')).to_have_value('Both, in turn')
    expect(page.locator('#toast')).to_be_hidden()
    page.wait_for_timeout(6500)
    assert take(live, target) == [], 'undone is not sent later'


def test_an_answer_goes_by_itself_and_giving_another_sends_the_one_before(page, live: Live) -> None:  # noqa: F811
    target = queue(live, *[question(f'q{n}', f'Question {n}?') for n in (1, 2, 3)])
    enter(page, live)
    row(page, 'Question 1?').click()
    option(page, 'Tabs').click()
    expect(title(page)).to_have_text('Question 2?')
    settle(page)
    option(page, 'Spaces').click()
    expect(page.locator('#toast')).to_contain_text('q2: Spaces')
    expect(page.locator('.section', has_text='On its way to Claude').locator('.item-row')).to_have_count(2)
    page.wait_for_timeout(300)
    assert given(live, target) == [('q1', ['Tabs'], '')]
    page.locator('#toast').wait_for(state='hidden', timeout=9000)
    page.wait_for_timeout(300)
    assert given(live, target) == [('q2', ['Spaces'], '')]


def test_the_page_does_not_go_back_to_a_question_whose_answer_is_still_on_its_way(page, live: Live) -> None:  # noqa: F811
    queue(live, question('q1', 'Question 1?'), question('q2', 'Question 2?'))
    page.set_viewport_size(PHONE)
    enter(page, live)
    posted = []
    page.route('**/responses', lambda route: posted.append(route))  # A slow server.
    option(page, 'Tabs').click()
    expect(title(page)).to_have_text('Question 2?')
    settle(page)
    option(page, 'Tabs').click()
    page.get_by_role('heading', name='Nothing waits for you.').wait_for()
    assert len(posted) == 1
    posted[0].continue_()
    page.wait_for_timeout(300)
    expect(page.get_by_role('heading', name='Nothing waits for you.')).to_be_visible()


def test_leaving_the_page_sends_what_was_held(page, live: Live) -> None:  # noqa: F811
    target = queue(live, question('q1', 'Tabs or spaces?'))
    enter(page, live)
    option(page, 'Tabs').click()
    # With nothing else to go on to, it stays, and offers the one Undo itself.
    note(page, 'You: Tabs. It goes to Claude in a few seconds.').wait_for()
    expect(page.get_by_role('button', name='Undo')).to_have_count(1)
    page.goto('about:blank')
    page.wait_for_timeout(700)
    assert given(live, target) == [('q1', ['Tabs'], '')]
    # And the next visit has nothing to warn of.
    page.goto(live.url + '/docket')
    page.get_by_role('heading', name='Nothing waits for you.').wait_for()
    row(page, 'Tabs or spaces?').click()
    note(page, 'You: Tabs').wait_for()
    assert page.locator('.note.bad').count() == 0


def test_an_answer_the_browser_never_sent_is_told_of_at_the_next_visit(page, live: Live) -> None:  # noqa: F811
    target = queue(live, question('q1', 'Tabs or spaces?'))
    enter(page, live)
    page.get_by_label('Your answer').fill('Tabs, for me')
    page.get_by_role('button', name='Send', exact=False).first.click()
    note(page, 'You: Tabs, for me').wait_for()
    kept = page.evaluate("localStorage.getItem('docket.unsent')")
    assert kept
    # As it is when the browser is stopped outright: kept here, and never sent.
    page.get_by_role('button', name='Undo').click()
    page.evaluate("kept => localStorage.setItem('docket.unsent', kept)", kept)
    page.reload()
    page.get_by_text('may not have been sent').wait_for()
    expect(page.get_by_label('Your answer')).to_have_value('Tabs, for me')
    assert take(live, target) == []
    page.reload()
    title(page).wait_for()
    assert page.get_by_text('may not have been sent').count() == 0, 'said once'


def test_a_held_answer_that_could_not_go_says_so(page, live: Live) -> None:  # noqa: F811
    target = queue(live, question('q1', 'Tabs or spaces?'), question('q2', 'Which port?'))
    enter(page, live)
    row(page, 'Tabs or spaces?').click()
    page.route('**/responses', lambda route: route.abort())
    option(page, 'Tabs').click()
    expect(page.locator('#toast')).to_contain_text('q1 was not sent', timeout=9000)
    page.unroute('**/responses')
    page.get_by_role('button', name='Look at it').click()
    expect(title(page)).to_have_text('Tabs or spaces?')
    expect(page.locator('.note.bad')).to_be_visible()
    option(page, 'Tabs').click()
    page.locator('#toast').wait_for(state='hidden', timeout=9000)
    page.wait_for_timeout(300)
    assert given(live, target) == [('q1', ['Tabs'], '')]


def test_undo_can_be_switched_off(page, live: Live) -> None:  # noqa: F811
    target = queue(live, question('q1', 'Tabs or spaces?'))
    enter(page, live)
    settings(page)
    page.get_by_label('so I can undo it').uncheck()
    page.reload()
    option(page, 'Tabs').click()
    note(page, 'You: Tabs').wait_for()
    page.wait_for_timeout(200)
    assert given(live, target) == [('q1', ['Tabs'], '')]
    expect(page.locator('#toast')).to_be_hidden()


def test_a_double_press_does_not_answer_the_next_question(page, live: Live) -> None:  # noqa: F811
    target = queue(live, question('q1', 'Question 1?'), question('q2', 'Question 2?'))
    enter(page, live)
    row(page, 'Question 1?').click()
    settle(page)
    option(page, 'Tabs').dblclick()
    expect(title(page)).to_have_text('Question 2?')
    page.locator('#toast').wait_for(state='hidden', timeout=9000)
    page.wait_for_timeout(300)
    assert given(live, target) == [('q1', ['Tabs'], '')]


def test_the_keyboard_answers_and_moves(page, live: Live) -> None:  # noqa: F811
    target = queue(live, *[question(f'q{n}', f'Question {n}?') for n in (1, 2, 3)])
    enter(page, live)
    row(page, 'Question 1?').click()
    page.keyboard.press('j')
    expect(title(page)).to_have_text('Question 2?')
    page.keyboard.press('k')
    expect(title(page)).to_have_text('Question 1?')
    # What is typed is words, not commands.
    page.get_by_label('Your answer').fill('')
    page.keyboard.type('j2k1')
    expect(page.get_by_label('Your answer')).to_have_value('j2k1')
    expect(title(page)).to_have_text('Question 1?')
    page.get_by_label('Your answer').fill('')
    title(page).click()
    page.keyboard.press('Control+2')
    page.keyboard.press('9')
    expect(page.locator('#toast')).to_be_hidden()
    settle(page)
    page.keyboard.press('2')
    expect(page.locator('#toast')).to_contain_text('q1: Spaces')
    expect(title(page)).to_have_text('Question 2?')
    # Off, for whoever presses keys by accident.
    settings(page)
    page.get_by_label('Answer with the number keys').uncheck()
    page.keyboard.press('Escape')
    expect(title(page)).to_have_text('Question 2?')
    settle(page)
    page.keyboard.press('1')
    page.keyboard.press('j')
    page.wait_for_timeout(300)
    expect(title(page)).to_have_text('Question 2?')
    page.locator('#toast').wait_for(state='hidden', timeout=9000)
    page.wait_for_timeout(300)
    assert given(live, target) == [('q1', ['Spaces'], '')]


def test_the_queue_is_told_apart_by_what_waiting_costs(page, live: Live) -> None:  # noqa: F811
    queue(live, question('q1', 'Whenever'), {**question('q2', 'Stuck'), 'meta': {'ifUnanswered': 'blocked', 'blocks': 'the release'}},
          {**question('q3', 'Chosen'), 'status': 'assumed', 'meta': {'assumption': 'Tabs'}},
          {**question('t1', 'Merge it'), 'kind': 'task', 'content': {'steps': ['Open it', 'Press Merge']}})
    enter(page, live)
    expect(page.locator('.section h2')).to_have_text(['Claude has stopped', 'When you have a minute', 'Claude already chose (1)'])
    expect(title(page)).to_have_text('Stuck')
    views = page.locator('#views')
    for name, count in (('Everything', 3), ('Claude has stopped', 1), ('Questions', 2), ('Tasks', 1), ('From people', 0)):
        expect(views.get_by_role('button', name=name)).to_have_text(re.compile(rf'{count}$'))
    views.get_by_role('button', name='Tasks').click()
    expect(page.locator('.item-row')).to_have_count(1)
    row(page, 'Merge it').click()
    # The steps are ticked off here, for the person alone.
    page.get_by_label('Open it').check()
    row(page, 'Merge it').click()
    expect(page.get_by_label('Open it')).to_be_checked()


def test_a_phone_shows_one_question_at_a_time(page, live: Live) -> None:  # noqa: F811
    target = queue(live, *[question(f'q{n}', f'Question {n}?') for n in (1, 2)])
    page.set_viewport_size(PHONE)
    enter(page, live)
    expect(title(page)).to_have_count(1)
    first = title(page).inner_text()
    expect(page.locator('#queue')).to_be_hidden()
    expect(page.locator('#rail')).to_be_hidden()
    settle(page)
    option(page, 'Tabs').click()
    expect(title(page)).not_to_have_text(first)
    # The list is a press away, and so is the way back.
    page.get_by_role('button', name='See all 1').click()
    expect(page.locator('.item-row')).to_have_count(2)
    expect(page.locator('#reading')).to_be_hidden()
    page.get_by_role('button', name='One at a time').click()
    settle(page)
    option(page, 'Spaces').click()
    page.get_by_role('heading', name='Nothing waits for you.').wait_for()
    page.get_by_role('button', name='Undo').click()
    expect(title(page)).to_have_count(1)
    settle(page)
    option(page, 'Tabs').click()
    page.get_by_role('heading', name='Nothing waits for you.').wait_for()
    page.locator('#toast').wait_for(state='hidden', timeout=9000)
    page.wait_for_timeout(300)
    assert sorted(given(live, target)) == [('q1', ['Tabs'], ''), ('q2', ['Tabs'], '')]


def test_each_shape_of_page_has_its_letters_from_this_server(page, live: Live) -> None:  # noqa: F811
    asked: list[str] = []
    page.on('request', lambda one: asked.append(one.url))
    enter(page, live)
    loaded = "async () => { await document.fonts.ready; return [...document.fonts].filter(one => one.status === 'loaded').map(one => one.family.replaceAll('\"', '')); }"
    assert page.evaluate(loaded) == ['Hanken Grotesk']
    page.set_viewport_size(PHONE)
    page.locator('body[data-size="phone"]').wait_for()
    page.wait_for_function("() => [...document.fonts].some(one => one.family.includes('Bricolage') && one.status === 'loaded')")
    assert all(one.startswith(live.url) for one in asked), asked


def test_looking_at_the_page_while_it_connects_does_not_start_that_over(page, live: Live) -> None:  # noqa: F811
    queue(live, question())
    connected: list[str] = []
    page.on('request', lambda one: connected.append(one.url) if one.url.endswith('/v1/events') else None)
    # As the browser says when a tab comes to the front, again and again while the page opens.
    page.add_init_script("setInterval(() => document.dispatchEvent(new Event('visibilitychange')), 5)")
    enter(page, live)
    expect(page.locator('#link')).to_have_text('Live')
    page.wait_for_timeout(1500)
    expect(page.locator('#link')).to_have_text('Live')
    assert len(connected) == 1


def test_a_count_stays_in_one_piece_beside_a_long_name(page, live: Live) -> None:  # noqa: F811
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        target = http.post('/v1/targets', json={'tool': 'cc-docket', 'session': 's9', 'name': 'long', 'cwd': 'c', 'machine': 'm',
                                                'root': '/work/a-rather-long-name-of-a-project-toolkit'}).json()['target']
        http.put(f'/v1/targets/{target}/items', json={'items': [question(f'q{n}', f'Question {n}?') for n in range(23)]}).raise_for_status()
    enter(page, live)
    count = page.locator('.project-chip .count')
    expect(count).to_have_text('23')
    assert count.evaluate('one => one.getClientRects().length === 1 && one.offsetHeight < 30')


def test_a_phone_says_when_it_shows_only_some(page, live: Live) -> None:  # noqa: F811
    queue(live, question('q1', 'A question'), {**question('t1', 'A task'), 'kind': 'task', 'content': {}})
    page.set_viewport_size(PHONE)
    enter(page, live)
    page.get_by_role('button', name='See all').click()
    page.get_by_role('button', name='Tasks').click()
    expect(page.locator('.item-row')).to_have_count(1)
    page.get_by_role('button', name='One at a time').click()
    expect(page.locator('#narrowed')).to_contain_text('Showing only: Tasks')
    page.get_by_role('button', name='Show everything').click()
    expect(page.locator('#narrowed')).to_be_hidden()
    expect(page.get_by_role('button', name='See all 2')).to_be_visible()


@pytest.mark.parametrize('scheme', ['light', 'dark'])
def test_nothing_of_the_list_shows_beside_the_way_in(page, live: Live, scheme: str) -> None:  # noqa: F811
    page.emulate_media(color_scheme=scheme)
    page.goto(live.url + '/docket')
    page.get_by_role('heading', name='Sign in', exact=True).wait_for()
    for part in ('#rail', '#queue', '#see-all'):
        expect(page.locator(part)).to_be_hidden()
