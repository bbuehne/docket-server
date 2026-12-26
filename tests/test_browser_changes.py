"""Changing an answer and dismissing a question on the Docket page, in a real
browser, with every answer signed for the session it is meant for."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx2
import pytest

pytest.importorskip('playwright')

from playwright.sync_api import expect  # noqa: E402
from test_browser import PASSWORD, Live, live, option, question, sign_in, take  # noqa: E402, F401

from eponine.signing import asked_digest  # noqa: E402

ORIGIN = 'the-sessions-own-id-0001'


def connect(live: Live, **more: Any) -> str:  # noqa: F811
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        return http.post('/v1/targets', json={
            'tool': 'cc-docket', 'session': 's1', 'name': 'bookshelf', 'cwd': '/shop', 'root': '/shop', 'machine': 'desk',
            'actions': ['change', 'decline'], 'origin': ORIGIN, **more}).raise_for_status().json()['target']


def decision(item_id: str = 'q1', choice: str | None = 'Tabs', **content: Any) -> dict[str, Any]:
    said = {'how': 'dismissed'} if choice is None else {'how': 'answered', 'answer': {'choices': [choice], 'text': ''}}
    return {'id': item_id, 'kind': 'question', 'title': 'Tabs or spaces?', 'decidedAt': time.time() - 600,
            'content': {'context': 'For the whole project.', 'options': ['Tabs', 'Spaces'], 'isMulti': False, **said, **content}}


def send(live: Live, target: str, *items: dict[str, Any], decided: tuple[dict[str, Any], ...] = ()) -> None:  # noqa: F811
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        http.put(f'/v1/targets/{target}/items', json={'items': list(items), 'decided': list(decided)}).raise_for_status()


def outcome(live: Live, target: str, response: int, **said: Any) -> None:  # noqa: F811
    with httpx2.Client(base_url=live.url, headers=live.as_session()) as http:
        http.post(f'/v1/targets/{target}/responses/{response}/outcome', json=said).raise_for_status()


def signed_words(given: dict[str, Any]) -> dict[str, Any]:
    """What the page signed, which the server found to match its signature."""
    return json.loads(given['signed'])


def open_answered(page: Any) -> None:
    page.get_by_role('button', name='Answered: you can still change these').click()
    page.locator('.item-row', has_text='Tabs or spaces?').click()


def test_an_answer_is_changed_from_the_folded_list_and_signed_for_its_session(page: Any, live: Live) -> None:  # noqa: F811
    target = connect(live)
    send(live, target, decided=(decision(),))
    sign_in(page, live)
    expect(page.get_by_role('button', name='Answered: you can still change these')).to_be_visible()
    expect(page.locator('.item-row')).to_have_count(0)
    open_answered(page)
    card = page.locator('.item')
    expect(card).to_contain_text('You answered: Tabs')
    expect(card).to_contain_text('told to rework what depended on it')
    expect(option(page, 'Tabs')).to_be_disabled()
    option(page, 'Spaces').click()
    expect(page.locator('.note', has_text='Spaces')).to_be_visible()

    [given] = take(live, target)
    assert (given['action'], given['item'], given['body']['choices']) == ('change', 'q1', ['Spaces'])
    assert signed_words(given)['origin'] == ORIGIN
    assert signed_words(given)['asked'] == asked_digest(decision())
    outcome(live, target, given['id'], accepted=True)
    send(live, target, decided=(decision(choice='Spaces'),))
    expect(card).to_contain_text('You answered: Spaces')
    expect(option(page, 'Spaces')).to_be_disabled()


def test_own_words_change_an_answer_and_nothing_written_sends_nothing(page: Any, live: Live) -> None:  # noqa: F811
    target = connect(live)
    send(live, target, decided=(decision(),))
    sign_in(page, live)
    open_answered(page)
    page.get_by_role('button', name='Send the new answer').click()
    expect(page.get_by_role('alert')).to_contain_text('Write an answer')
    assert take(live, target) == []
    page.get_by_label('Your new answer').fill('Neither.')
    page.get_by_role('button', name='Send the new answer').click()
    expect(page.locator('.note', has_text='Neither.')).to_be_visible()
    [given] = take(live, target)
    assert given['body']['text'] == 'Neither.' and given['body']['choices'] == []


def test_a_change_can_be_undone_before_it_goes(page: Any, live: Live) -> None:  # noqa: F811
    target = connect(live)
    send(live, target, decided=(decision(),))
    sign_in(page, live)
    open_answered(page)
    page.evaluate("localStorage.removeItem('docket.undo')")
    option(page, 'Spaces').click()
    page.locator('.item').get_by_role('button', name='Undo').click()
    expect(option(page, 'Spaces')).to_be_enabled()
    assert take(live, target) == []


def test_a_question_is_dismissed_and_can_be_answered_after_all(page: Any, live: Live) -> None:  # noqa: F811
    target = connect(live)
    send(live, target, question())
    sign_in(page, live)
    page.locator('.item-row', has_text='Tabs or spaces?').click()
    page.locator('.item').get_by_role('button', name='Dismiss').click()
    expect(page.locator('.note', has_text='Dismissed, without an answer')).to_be_visible()
    [given] = take(live, target)
    assert given['action'] == 'decline' and signed_words(given)['origin'] == ORIGIN
    outcome(live, target, given['id'], accepted=True)
    send(live, target, decided=(decision(choice=None),))
    open_answered(page)
    expect(page.locator('.item')).to_contain_text('You dismissed this.')
    option(page, 'Tabs').click()
    expect(page.locator('.note', has_text='Tabs')).to_be_visible()
    [given] = take(live, target)
    assert (given['action'], given['body']['choices']) == ('change', ['Tabs'])


def test_a_session_that_takes_neither_offers_neither(page: Any, live: Live) -> None:  # noqa: F811
    target = connect(live, actions=[])
    send(live, target, question('q2', 'Which name?'), decided=(decision(),))
    sign_in(page, live)
    page.locator('.item-row', has_text='Which name?').click()
    expect(option(page, 'Tabs')).to_be_visible()
    expect(page.get_by_role('button', name='Dismiss')).to_have_count(0)
    expect(page.get_by_text('you can still change these')).to_have_count(0)


def test_someone_elses_change_waits_for_the_owner_who_sends_it_on(page: Any, live: Live, browser: Any) -> None:  # noqa: F811
    target = connect(live)
    dana = live.store.add_person('dana')
    live.store.set_password(dana, PASSWORD)
    live.store.add_share(1, 'desk', '/shop', person_id=dana, can_answer=True, straight_through=True)
    send(live, target, question())
    theirs = browser.new_context().new_page()
    theirs.add_init_script("localStorage.setItem('docket.undo', 'no')")
    theirs.goto(live.url + '/docket')
    theirs.get_by_label('Name', exact=True).fill('dana')
    theirs.get_by_label('Password', exact=True).fill(PASSWORD)
    theirs.get_by_role('button', name='Sign in').click()
    theirs.locator('.item-row', has_text='Tabs or spaces?').click()
    expect(theirs.get_by_role('button', name='Dismiss')).to_have_count(0)
    option(theirs, 'Tabs').click()
    expect(theirs.locator('.note', has_text='Tabs')).to_be_visible()
    [given] = take(live, target)
    outcome(live, target, given['id'], accepted=True)
    send(live, target, decided=({**decision(), 'fromResponse': given['id']},))
    open_answered(theirs)
    option(theirs, 'Spaces').click()
    expect(theirs.get_by_text('Spaces', exact=False).first).to_be_visible()

    sign_in(page, live)
    page.locator('.item-row', has_text='Tabs or spaces?').first.click()
    expect(page.get_by_text('dana wants to change their answer')).to_be_visible()
    expect(page.get_by_text('The answer now: Tabs')).to_be_visible()
    assert take(live, target) == []
    page.get_by_role('button', name='Send the change').click()
    expect(page.get_by_role('button', name='Send the change')).to_have_count(0)
    [given] = take(live, target)
    assert (given['action'], given['body']['choices'], signed_words(given)['origin']) == ('change', ['Spaces'], ORIGIN)
