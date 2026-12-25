"""What an outside review of the pages found, in a real browser (see
test_browser.py): each stays mended."""

from __future__ import annotations

import secrets

import httpx2
import pytest

pytest.importorskip('playwright')

from playwright.sync_api import expect  # noqa: E402
from test_browser import at_once, leave, live, Live, note, option, PASSWORD, question, queue, settings, sign_in, take  # noqa: E402, F401

#: A push service that is always there, in place of the browser's own, which
#: needs one on the internet. The worker and its registration are real.
PUSH = """(() => {
  const made = () => ({ endpoint: 'https://fcm.googleapis.com/fcm/send/this-device',
    toJSON() { return { endpoint: this.endpoint, keys: { p256dh: 'BPxx', auth: 'AAAA' } }; },
    unsubscribe: async () => { localStorage.removeItem('test.sub'); return true; } });
  PushManager.prototype.getSubscription = async () => (localStorage.getItem('test.sub') ? made() : null);
  PushManager.prototype.subscribe = async () => { localStorage.setItem('test.sub', '1'); return made(); };
  Notification.requestPermission = async () => 'granted';
})()"""

#: The event stream goes silent, as a connection that died does, once asked to.
STALL = """(() => {
  const real = window.fetch;
  window.fetch = async (where, how) => {
    const answer = await real(where, how);
    if (String(where) !== '/v1/events' || !answer.ok) return answer;
    const reader = answer.body.getReader();
    const dead = () => window.stalled && new Promise(() => {});
    return new Response(new ReadableStream({ async pull(to) {
      const { value, done } = await reader.read();
      await dead();
      if (done) to.close(); else to.enqueue(value);
    } }), { status: answer.status, headers: answer.headers });
  };
})()"""


def person(live: Live, name: str) -> tuple[int, httpx2.Client]:  # noqa: F811
    """Someone more, and their own program."""
    made = live.store.add_person(name)
    live.store.set_password(made, PASSWORD)
    return made, program(live, made)


def program(live: Live, who: int = 1) -> httpx2.Client:  # noqa: F811
    key = 'dkc_' + secrets.token_urlsafe(16)
    live.store.add_key(who, 'program', 'client', {'see', 'answer'}, key)
    return httpx2.Client(base_url=live.url, headers={'Authorization': f'Bearer {key}'})


def enter(page, live: Live, name: str, where: str = '/docket') -> None:  # noqa: F811
    page.goto(live.url + where)
    page.get_by_label('Name', exact=True).fill(name)
    page.get_by_label('Password', exact=True).fill(PASSWORD)
    page.get_by_role('button', name='Sign in').click()


def ask(live: Live, target: str, title: str) -> int:  # noqa: F811
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        return http.post(f'/v1/targets/{target}/stakeholder-questions',
                         json={'title': title, 'options': ['Yes', 'No']}).json()['id']


def test_notifications_are_on_until_their_person_signs_out(page, live: Live) -> None:  # noqa: F811
    page.add_init_script(PUSH)
    sign_in(page, live)
    settings(page)
    page.locator('#notify-toggle').click()
    page.get_by_text('On for this device.').wait_for()
    assert len(live.store.subscriptions_of(1)) == 1

    # The sign-in ran out; a new one takes them over.
    page.context.clear_cookies()
    live.store._run('UPDATE keys SET revoked_at = 1 WHERE label != ?', ('test session',))
    assert live.store.subscriptions_of(1) == []
    sign_in(page, live)
    settings(page)
    page.get_by_text('On for this device.').wait_for()
    assert len(live.store.subscriptions_of(1)) == 1

    # Someone else signs in without this person having signed out.
    page.context.clear_cookies()
    dana, _ = person(live, 'dana')
    enter(page, live, 'dana')
    settings(page)
    page.get_by_text('Off for this device.').wait_for()
    assert live.store.subscriptions_of(dana) == [] and page.evaluate("localStorage.getItem('test.sub')") is None


#: Taking a device's notifications over is slow to leave the browser.
SLOW_PUT = """(() => {
  const real = window.fetch;
  window.fetch = async (where, how) => {
    if (sessionStorage.getItem('slow') && String(where) === '/v1/push/subscription') {
      console.info('taking over');
      await new Promise(resolve => setTimeout(resolve, 700));
    }
    return real(where, how);
  };
})()"""


def test_notifications_being_taken_over_do_not_outlive_the_key(page, live: Live) -> None:  # noqa: F811
    page.add_init_script(PUSH)
    page.add_init_script(SLOW_PUT)
    live.store.add_key(1, 'pasted', 'client', {'see', 'answer'}, 'dkc_pasted')
    at_once(page)
    page.goto(live.url + '/docket')
    page.get_by_text('Use a key instead').click()
    page.get_by_label('Client key').fill('dkc_pasted')
    page.get_by_role('button', name='Connect').click()
    settings(page)
    page.locator('#notify-toggle').click()
    page.get_by_text('On for this device.').wait_for()
    page.evaluate("sessionStorage.setItem('slow', '1')")
    with page.expect_console_message(lambda said: said.text == 'taking over'):
        page.reload()
    leave(page, 'Forget key')
    page.get_by_text('Forgotten.').wait_for()
    page.wait_for_timeout(1000)
    assert live.store.subscriptions_of(1) == []


@pytest.mark.parametrize('where', ['/docket', '/docket/keys'])
def test_forgetting_a_key_ends_this_browsers_notifications(page, live: Live, where: str) -> None:  # noqa: F811
    page.add_init_script(PUSH)
    live.store.add_key(1, 'pasted', 'client', {'see', 'answer'}, 'dkc_pasted')
    at_once(page)
    page.goto(live.url + '/docket')
    page.get_by_text('Use a key instead').click()
    page.get_by_label('Client key').fill('dkc_pasted')
    page.get_by_role('button', name='Connect').click()
    settings(page)
    page.locator('#notify-toggle').click()
    page.get_by_text('On for this device.').wait_for()
    page.goto(live.url + where)
    leave(page, 'Forget key')
    page.get_by_text('Forgotten.').wait_for()
    assert live.store.subscriptions_of(1) == [] and page.evaluate("localStorage.getItem('test.sub')") is None


def on_the_keys_page(page, live: Live) -> None:  # noqa: F811
    live.store.add_key(1, 'pasted', 'client', {'see', 'answer'}, 'dkc_pasted')
    page.goto(live.url + '/docket/keys')
    page.get_by_text('Use a key instead').click()
    page.get_by_label('Client key').fill('dkc_pasted')
    page.get_by_role('button', name='Connect').click()


def test_forgetting_a_key_while_the_page_is_still_opening_says_so(page, live: Live) -> None:  # noqa: F811
    """The key list waits for this device's signing key: asked for once the key
    is gone, its refusal must not take the place of what the page said."""
    held = []
    page.route('**/v1/signing-key', held.append)
    with page.expect_request('**/v1/signing-key'):
        on_the_keys_page(page, live)
    leave(page, 'Forget key')
    page.get_by_text('Forgotten.').wait_for()
    held[0].continue_()
    page.wait_for_timeout(700)
    expect(page.locator('#signin-error')).to_have_text('Forgotten. Paste a key to connect again.')


def test_what_arrives_after_the_key_is_forgotten_is_not_shown(page, live: Live) -> None:  # noqa: F811
    held = []
    page.route('**/v1/keys', held.append)
    with page.expect_request('**/v1/keys'):
        on_the_keys_page(page, live)
    leave(page, 'Forget key')
    page.get_by_text('Forgotten.').wait_for()
    held[0].continue_()
    page.wait_for_timeout(700)
    expect(page.locator('#key-list')).to_be_empty()
    expect(page.locator('#signin-error')).to_have_text('Forgotten. Paste a key to connect again.')


def test_what_is_being_written_under_a_stakeholder_question_stays(page, live: Live) -> None:  # noqa: F811
    dana, danas = person(live, 'dana')
    target = queue(live, question())
    live.store.add_share(1, 'm', 'r', person_id=dana, stakeholder=True)
    first = ask(live, target, 'Should prices round?')
    mine = program(live)
    mine.post(f'/v1/stakeholder-questions/{first}/send', json={}).raise_for_status()
    sign_in(page, live)
    page.locator('.item-row', has_text='Should prices round?').click()
    own = page.get_by_label('Your decision, in your own words')
    own.fill('My considered decision')
    own.evaluate('box => { box.focus(); box.setSelectionRange(3, 13); }')
    danas.post(f'/v1/stakeholder-questions/{first}/answer', json={'choice': 'Yes'}).raise_for_status()
    page.get_by_text('dana: Yes').wait_for()
    expect(own).to_have_value('My considered decision')
    page.keyboard.type('hasty')
    expect(own).to_have_value('My hasty decision')

    second = ask(live, target, 'A draft')
    page.locator('.item-row', has_text='A draft').click()
    draft = page.locator(f'#s{second}').get_by_label('Question', exact=True)
    draft.fill('A better title')
    third = ask(live, target, 'Another draft')
    page.locator(f'[data-focus="s/{third}/row"]').wait_for()
    expect(draft).to_have_value('A better title')

    # One failed reading leaves what was there.
    page.route('**/v1/stakeholder-questions', lambda route: route.fulfill(status=502, body=''))
    with page.expect_response('**/v1/stakeholder-questions'):
        ask(live, target, 'A third')
    page.wait_for_timeout(200)
    expect(draft).to_have_value('A better title')


def test_a_stakeholders_answer_is_sent_once_however_often_pressed(page, live: Live) -> None:  # noqa: F811
    dana, _ = person(live, 'dana')
    target = queue(live, question())
    live.store.add_share(1, 'm', 'r', person_id=dana, stakeholder=True)
    asked = ask(live, target, 'Should prices round?')
    program(live).post(f'/v1/stakeholder-questions/{asked}/send', json={}).raise_for_status()
    enter(page, live, 'dana')
    sent: list = []
    page.on('request', lambda one: sent.append(one.url) if one.url.endswith('/answer') else None)
    page.get_by_role('button', name='Yes', exact=True).click()
    page.get_by_role('button', name='Send my answer').dblclick()
    page.get_by_text('Your answer: Yes').wait_for()
    expect(page.get_by_role('button', name='Change my answer')).to_be_enabled()
    assert len(sent) == 1


def test_a_stream_gone_silent_is_not_called_live(page, live: Live) -> None:  # noqa: F811
    page.add_init_script(STALL)
    page.clock.install()
    target = queue(live, question())
    sign_in(page, live)
    page.get_by_text('Live', exact=True).wait_for()
    page.locator('.item-row').click()
    page.evaluate('window.stalled = true')
    # The reply to an answer is taken at its word, though the stream says nothing.
    option(page, 'Spaces').click()
    note(page, 'You: Spaces').wait_for()
    assert len(take(live, target)) == 1
    page.evaluate('window.stalled = false')
    page.clock.run_for(61_000)
    page.get_by_text('Reconnecting').wait_for()
    page.clock.run_for(3_000)
    page.get_by_text('Live', exact=True).wait_for()
    note(page, 'With the session').wait_for()


def test_coming_back_online_does_not_wait_out_the_pause(page, live: Live) -> None:  # noqa: F811
    page.clock.install()
    queue(live, question())
    sign_in(page, live)
    page.get_by_text('Live', exact=True).wait_for()
    live.stop()
    for seconds in (1, 2, 4, 8):
        page.get_by_text(f'Reconnecting in {seconds} s').wait_for()
        page.clock.run_for(seconds * 1000)
    page.get_by_text('Reconnecting in 16 s').wait_for()
    live.start()
    page.evaluate("window.dispatchEvent(new Event('online'))")
    page.get_by_text('Live', exact=True).wait_for(timeout=5000)


def test_a_choice_that_was_taken_away_is_not_sent(page, live: Live) -> None:  # noqa: F811
    asked = {**question(), 'content': {'options': ['Keep', 'Delete all'], 'isMulti': True}}
    target = queue(live, asked)
    sign_in(page, live)
    page.locator('.item-row').click()
    option(page, 'Delete all').click()
    page.get_by_label('Your answer').fill('And tidy up.')
    queue(live, {**asked, 'title': 'Which now?', 'content': {'options': ['Keep', 'Archive'], 'isMulti': True}})
    page.locator('.title', has_text='Which now?').wait_for()
    expect(page.get_by_label('Your answer')).to_have_value('And tidy up.')
    option(page, 'Archive').click()
    page.get_by_role('button', name='Send', exact=True).click()
    note(page, 'You: Archive').wait_for()
    assert take(live, target)[0]['body']['choices'] == ['Archive']


def test_words_for_one_question_never_show_under_the_next_of_its_name(page, live: Live) -> None:  # noqa: F811
    queue(live, question())
    sign_in(page, live)
    page.locator('.item-row').click()
    page.get_by_label('Your answer').fill('Tabs, always')
    queue(live)
    page.locator('article.item').wait_for(state='detached')
    queue(live, question())
    expect(page.get_by_label('Your answer')).to_have_value('Tabs, always')
    queue(live)
    page.locator('article.item').wait_for(state='detached')
    queue(live, question('q1', 'Delete the database?'))
    page.locator('.title', has_text='Delete the database?').wait_for()
    expect(page.get_by_label('Your answer')).to_have_value('')


def test_the_keyboard_keeps_its_place(page, live: Live) -> None:  # noqa: F811
    page.clock.install()
    queue(live, question(), question('q2', 'The second'))
    sign_in(page, live)
    page.get_by_text('Live', exact=True).wait_for()
    place = "document.activeElement.dataset.focus || document.activeElement.dataset.key || document.activeElement.tagName"
    page.locator('.item-row').first.focus()
    page.keyboard.press('Enter')
    assert page.evaluate(place).endswith('/q1'), 'opening a row moves to its card'
    box = page.get_by_label('Your answer')
    box.click()
    page.keyboard.type('hello world')
    for _ in range(5):
        page.keyboard.press('ArrowLeft')
    page.clock.run_for(61_000)
    # Something else changes too.
    queue(live, question(), question('q2', 'The second, reworded'))
    page.locator('.item-row', has_text='The second, reworded').wait_for()
    page.keyboard.type('big ')
    expect(box).to_have_value('hello big world')
    option(page, 'Spaces').focus()
    page.clock.run_for(61_000)
    assert page.evaluate(place).endswith('/option/Spaces')
    # The item itself changes: its card is drawn again, the place kept.
    queue(live, question('q1', 'Tabs or spaces, then?'), question('q2', 'The second'))
    page.locator('.title', has_text='Tabs or spaces, then?').wait_for()
    assert page.evaluate(place).endswith('/option/Spaces')
    page.keyboard.press('j')
    assert page.evaluate(place).endswith('/q2'), 'J goes on to the next, and the place with it'


def test_clearing_what_claude_moved_on_from_keeps_to_the_search(page, live: Live) -> None:  # noqa: F811
    target = queue(live, *[{**question(f'q{n}', title), 'status': 'assumed'} for n, title in enumerate(['Alpha', 'Beta'])])
    sign_in(page, live)
    page.get_by_role('button', name='Claude already chose (2)').click()
    page.get_by_role('button', name='Keep all of these (2)').wait_for()
    page.get_by_label('Search questions').fill('alpha')
    page.once('dialog', lambda dialog: dialog.accept())
    page.get_by_role('button', name='Keep all of these (1)').click()
    page.get_by_role('button', name='Keep all of these').wait_for(state='hidden')
    assert [one['item'] for one in take(live, target)] == ['q0']


def test_words_written_while_an_answer_is_on_its_way_are_kept(page, live: Live) -> None:  # noqa: F811
    target = queue(live, {**question(), 'content': {}})
    sign_in(page, live)
    page.locator('.item-row').click()
    page.get_by_text('Live', exact=True).wait_for()
    held: list = []
    page.route('**/responses', held.append)
    box = page.get_by_label('Your answer')
    box.fill('first')
    page.get_by_role('button', name='Send answer').click()
    page.get_by_text('Sending').wait_for()
    box.press_sequentially(' and more')
    held[0].continue_()
    note(page, 'You: first').wait_for()
    [given] = take(live, target)
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        http.post(f"/v1/targets/{target}/responses/{given['id']}/outcome", json={'accepted': True}).raise_for_status()
    expect(box).to_have_value('first and more')


def test_an_option_that_cannot_be_sent_says_why(page, live: Live) -> None:  # noqa: F811
    target = queue(live, {**question(), 'content': {'options': ['x' * 301, 'two\nlines', 'y' * 300]}})
    sign_in(page, live)
    page.locator('.item-row').click()
    for name in ('xxx', 'two'):
        page.get_by_role('button', name=name).click()
        page.get_by_text("That option can't be sent as a choice").wait_for()
    assert take(live, target) == []
    page.get_by_role('button', name='yyy').click()
    page.get_by_text('Waiting for the session').wait_for()


def test_a_link_to_a_decided_question_shows_it(page, live: Live) -> None:  # noqa: F811
    dana, _ = person(live, 'dana')
    target = queue(live, question())
    live.store.add_share(1, 'm', 'r', person_id=dana, stakeholder=True)
    asked = ask(live, target, 'An old one')
    mine = program(live)
    mine.post(f'/v1/stakeholder-questions/{asked}/send', json={}).raise_for_status()
    mine.post(f'/v1/stakeholder-questions/{asked}/decide', json={'text': 'Yes'}).raise_for_status()
    enter(page, live, 'dana', f'/docket#s{asked}')
    expect(page.locator(f'#s{asked}')).to_be_visible()


def test_approving_lets_in_the_machine_that_is_shown(page, live: Live) -> None:  # noqa: F811
    with httpx2.Client(base_url=live.url) as http:
        shown, other = (http.post('/v1/device', json={'label': label}).json() for label in ('My laptop', 'Another'))
    sign_in(page, live, '/docket/connect')
    page.get_by_label('Code').fill(shown['userCode'])
    page.get_by_role('button', name='Look it up').click()
    page.get_by_text('My laptop').wait_for()
    page.get_by_label('Code').fill(other['userCode'])
    expect(page.get_by_role('button', name='Approve')).to_be_hidden()
    page.get_by_role('button', name='Look it up').click()
    page.get_by_text('Another').wait_for()
    page.get_by_role('button', name='Approve').click()
    page.get_by_text('Approved.').wait_for()
    with httpx2.Client(base_url=live.url) as http:
        states = [http.post('/v1/device/token', json={'deviceCode': one['deviceCode']}).json()['status'] for one in (shown, other)]
    assert states == ['pending', 'approved']


def test_nothing_runs_off_a_narrow_screen(page, live: Live) -> None:  # noqa: F811
    dana, _ = person(live, 'dana')
    long = 'Averylongunbrokenname_' * 4
    target = queue(live, *[{**question(f'q{n}', long), 'meta': {
        'group': long, 'priority': 'high', 'ifUnanswered': 'blocked', 'blocks': long}} for n in range(2)])
    live.store.add_share(1, 'm', 'r', person_id=dana, stakeholder=True)
    ask(live, target, long)
    team = live.store.add_team(long)
    live.store.set_member(team, 1, True)
    sign_in(page, live)
    page.locator('.item-row').first.click()
    page.set_viewport_size({'width': 320, 'height': 700})
    page.locator('body[data-size="phone"]').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth') <= 320
    page.get_by_role('button', name='See all').click()
    assert page.evaluate('document.documentElement.scrollWidth') <= 320
    page.goto(live.url + '/docket/keys')
    page.locator('.team').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth') <= 320
