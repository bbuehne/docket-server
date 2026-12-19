"""Signing in: a browser with a password, and a machine by device code."""

from __future__ import annotations

import io
import sqlite3

import pytest

from docket_server import main
from docket_server.app import BROWSER_DAYS, DEVICE_LIFETIME, SIGN_IN_FAILURES
from docket_server.store import Store
from test_server import World, connect, world  # noqa: F401

PASSWORD = 'correct horse battery'


def store_of(world: World) -> Store:  # noqa: F811
    return world.http.app.state.store  # type: ignore[attr-defined]


def with_password(world: World) -> None:  # noqa: F811
    store = store_of(world)
    store.set_password(store.person_by_name('barry')['id'], PASSWORD)


def sign_in(world: World, password: str = PASSWORD, name: str = 'barry', **headers: str):  # noqa: F811
    return world.http.post('/v1/signin', json={'name': name, 'password': password}, headers=headers)


def cookie_of(answer) -> dict[str, str]:
    # The cookie is marked secure, so the test client (plain http) won't send
    # it back by itself: it is passed by hand, as a browser on https would.
    secret = answer.cookies.get('docket_key')
    assert secret
    return {'Cookie': f'docket_key={secret}'}


def test_a_browser_signs_in_and_acts_as_its_person(world: World) -> None:  # noqa: F811
    with_password(world)
    assert sign_in(world, 'wrong password here').status_code == 401
    assert sign_in(world, name='nobody').status_code == 401

    answer = sign_in(world, **{'User-Agent': 'Firefox on a phone'})
    assert answer.status_code == 200, answer.text
    assert answer.json()['person'] == 'barry'
    header = answer.headers['set-cookie'].lower()
    assert 'httponly' in header and 'samesite=strict' in header and 'secure' in header
    assert 'dkc_' not in answer.text, 'the key is in the cookie only'

    cookie = cookie_of(answer)
    assert world.http.get('/v1/targets', headers=cookie).status_code == 200
    me = world.http.get('/v1/me', headers=cookie).json()
    assert me['person'] == 'barry' and me['kind'] == 'client' and me['scopes'] == ['answer', 'see']
    assert me['label'] == 'A browser', 'no browser it knows in that user-agent'
    assert me['expiresAt'] == pytest.approx(world.clock.at + BROWSER_DAYS * 86400)


def test_a_change_made_with_the_cookie_must_come_from_the_servers_own_page(world: World) -> None:  # noqa: F811
    with_password(world)
    cookie = cookie_of(sign_in(world))
    body = {'movedOn': 'correction'}
    elsewhere = world.http.put('/v1/settings', json=body, headers={**cookie, 'Origin': 'https://evil.example'})
    assert elsewhere.status_code == 403
    cross_site = world.http.put('/v1/settings', json=body, headers={**cookie, 'Sec-Fetch-Site': 'cross-site'})
    assert cross_site.status_code == 403
    own = world.http.put('/v1/settings', json=body, headers={**cookie, 'Origin': 'http://testserver'})
    assert own.status_code == 200
    # Reading is fine from anywhere the browser sends the cookie.
    assert world.http.get('/v1/targets', headers={**cookie, 'Origin': 'https://evil.example'}).status_code == 200
    assert sign_in(world, Origin='https://evil.example').status_code == 403


def test_signing_out_and_time_both_end_a_browsers_key(world: World) -> None:  # noqa: F811
    with_password(world)
    cookie = cookie_of(sign_in(world))
    assert world.http.post('/v1/signout', headers=cookie).status_code == 200
    assert world.http.get('/v1/targets', headers=cookie).status_code == 401

    later = cookie_of(sign_in(world))
    world.clock.advance(BROWSER_DAYS * 86400 + 1)
    assert world.http.get('/v1/targets', headers=later).status_code == 401


def test_repeated_failures_stop_sign_in_for_a_while(world: World) -> None:  # noqa: F811
    with_password(world)
    for _ in range(SIGN_IN_FAILURES):
        assert sign_in(world, 'not the password').status_code == 401
    assert sign_in(world).status_code == 429, 'even the right password waits'


def test_a_machine_signs_in_by_a_code_its_person_approves(world: World) -> None:  # noqa: F811
    started = world.http.post('/v1/device', json={'label': "Barry's desktop, Claude Code"},
                              headers={'Host': 'docket.example.com', 'X-Forwarded-Proto': 'https'})
    assert started.status_code == 200, started.text
    device = started.json()
    assert device['verificationUri'] == 'https://docket.example.com/docket/connect'
    assert device['expiresIn'] == DEVICE_LIFETIME and device['interval'] > 0

    def poll() -> dict:
        return world.http.post('/v1/device/token', json={'deviceCode': device['deviceCode']}).json()

    assert poll() == {'status': 'pending', 'key': None}
    # A key that can only see can't let a machine in.
    typed = device['userCode'].lower().replace('-', '')
    assert world.http.get(f'/v1/device/{typed}', headers=world.as_('dashboard')).status_code == 403
    shown = world.http.get(f'/v1/device/{typed}', headers=world.as_('phone')).json()
    assert shown['label'] == "Barry's desktop, Claude Code" and shown['userCode'] == device['userCode']

    decided = world.http.post('/v1/device/decide', json={'userCode': typed, 'approve': True},
                              headers=world.as_('phone'))
    assert decided.json() == {'approved': True}

    got = poll()
    assert got['status'] == 'approved' and got['key'].startswith('dks_')
    assert poll() == {'status': 'expired', 'key': None}, 'the key is handed over once'

    world.keys['desktop'] = got['key']
    answer = world.http.post('/v1/targets', headers=world.as_('desktop'), json={
        'tool': 'cc-docket', 'session': 's9', 'name': 'n', 'cwd': 'c', 'root': 'r', 'machine': 'm'})
    assert answer.status_code == 200
    me = world.http.get('/v1/me', headers=world.as_('desktop')).json()
    assert me['kind'] == 'session' and me['label'] == "Barry's desktop, Claude Code" and me['expiresAt'] is None
    # The code can't be approved twice.
    again = world.http.post('/v1/device/decide', json={'userCode': typed, 'approve': True}, headers=world.as_('phone'))
    assert again.status_code == 404


def test_a_refused_or_forgotten_code_gives_no_key(world: World) -> None:  # noqa: F811
    refused = world.http.post('/v1/device', json={'label': 'unknown laptop'}).json()
    world.http.post('/v1/device/decide', json={'userCode': refused['userCode'], 'approve': False},
                    headers=world.as_('phone'))
    assert world.http.post('/v1/device/token', json={'deviceCode': refused['deviceCode']}).json()['status'] == 'denied'

    forgotten = world.http.post('/v1/device', json={'label': 'laptop'}).json()
    world.clock.advance(DEVICE_LIFETIME + 1)
    assert world.http.post('/v1/device/token', json={'deviceCode': forgotten['deviceCode']}).json()['status'] == 'expired'
    late = world.http.post('/v1/device/decide', json={'userCode': forgotten['userCode'], 'approve': True},
                           headers=world.as_('phone'))
    assert late.status_code == 404
    assert world.http.post('/v1/device/token', json={'deviceCode': 'made-up'}).json()['status'] == 'expired'


def test_dana_approving_a_code_signs_the_machine_in_as_dana(world: World) -> None:  # noqa: F811
    device = world.http.post('/v1/device', json={'label': "Dana's laptop"}).json()
    world.http.post('/v1/device/decide', json={'userCode': device['userCode'], 'approve': True},
                    headers=world.as_('dana'))
    key = world.http.post('/v1/device/token', json={'deviceCode': device['deviceCode']}).json()['key']
    assert world.http.get('/v1/me', headers={'Authorization': f'Bearer {key}'}).json()['person'] == 'dana'


def test_the_password_command_reads_a_pipe_and_refuses_short_ones(tmp_path, monkeypatch, capsys) -> None:
    db = str(tmp_path / 'db.sqlite3')
    assert main(['--db', db, 'person', 'add', 'barry']) == 0
    monkeypatch.setattr('sys.stdin', io.StringIO('short\n'))
    assert main(['--db', db, 'password', 'barry']) == 1
    assert 'at least 12' in capsys.readouterr().err
    monkeypatch.setattr('sys.stdin', io.StringIO(PASSWORD + '\n'))
    assert main(['--db', db, 'password', 'barry']) == 0
    store = Store(db)
    try:
        assert store.person_for_password('barry', PASSWORD) is not None
        assert store.person_for_password('barry', PASSWORD + '!') is None
        stored = store.person_by_name('barry')['password_hash']
        assert stored.startswith('scrypt$') and PASSWORD not in stored
    finally:
        store.close()


def test_an_older_database_gains_the_new_columns(tmp_path) -> None:
    path = tmp_path / 'old.sqlite3'
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE people (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
          moved_on TEXT NOT NULL DEFAULT 'review', created_at REAL NOT NULL);
        CREATE TABLE keys (id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL, label TEXT NOT NULL,
          kind TEXT NOT NULL, scopes TEXT NOT NULL, hash TEXT UNIQUE NOT NULL, created_at REAL NOT NULL,
          revoked_at REAL, last_used_at REAL);
        INSERT INTO people (name, created_at) VALUES ('barry', 1);
    """)
    old.close()
    store = Store(path)
    try:
        store.set_password(store.person_by_name('barry')['id'], PASSWORD)
        assert store.person_for_password('barry', PASSWORD) is not None
        store.add_key(1, 'browser', 'client', {'see'}, 'dkc_x', expires_at=10.0)
    finally:
        store.close()


def test_an_app_signs_in_by_code_for_a_client_key_that_answers(world: World) -> None:  # noqa: F811
    device = world.http.post('/v1/device', json={'label': "Sam's iPhone, docket app", 'kind': 'client',
                                                 'scopes': ['see', 'answer']}).json()
    shown = world.http.get(f"/v1/device/{device['userCode']}", headers=world.as_('phone')).json()
    assert shown['kind'] == 'client' and shown['scopes'] == ['answer', 'see']
    world.http.post('/v1/device/decide', json={'userCode': device['userCode'], 'approve': True}, headers=world.as_('phone'))
    got = world.http.post('/v1/device/token', json={'deviceCode': device['deviceCode']}).json()
    assert got['status'] == 'approved' and got['key'].startswith('dkc_')

    world.keys['iphone'] = got['key']
    me = world.http.get('/v1/me', headers=world.as_('iphone')).json()
    assert me['kind'] == 'client' and me['scopes'] == ['answer', 'see'] and me['expiresAt'] is None
    assert world.http.get('/v1/targets', headers=world.as_('iphone')).status_code == 200
    # It can't act as a machine publishing sessions.
    assert world.http.post('/v1/targets', headers=world.as_('iphone'), json={}).status_code in (403, 422)

    # A machine that asks for nothing still gets a session key, as before.
    machine = world.http.post('/v1/device', json={'label': 'desktop'}).json()
    assert world.http.get(f"/v1/device/{machine['userCode']}", headers=world.as_('phone')).json()['kind'] == 'session'


def test_a_device_must_ask_for_a_key_that_makes_sense(world: World) -> None:  # noqa: F811
    for body in ({'label': 'x', 'kind': 'session', 'scopes': ['see']}, {'label': 'x', 'kind': 'client', 'scopes': []},
                 {'label': 'x', 'kind': 'client', 'scopes': ['answer']}):
        assert world.http.post('/v1/device', json=body).status_code == 400, body
    assert world.http.post('/v1/device', json={'label': 'x', 'kind': 'admin'}).status_code == 422


def test_a_browser_key_is_named_the_way_a_person_would_say_it() -> None:
    from docket_server.app import browser_name

    cases = {
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) '
        'Version/27.2 Safari/605.1.15': 'Safari on Mac',
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/159.0.0.0 Safari/537.36': 'Chrome on Windows',
        'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) '
        'Version/27.2 Mobile/15E148 Safari/604.1': 'Safari on iPhone',
        'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) '
        'CriOS/159.0 Mobile/15E148 Safari/604.1': 'Chrome on iPhone',
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/159.0.0.0 Safari/537.36 Edg/159.0.0.0': 'Edge on Windows',
        'Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0': 'Firefox on Linux',
        'Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0 Mobile Safari/537.36':
            'Chrome on Android',
        'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) '
        'Version/27.2 Mobile/15E1': 'Safari on iPhone',
        'curl/8.0': 'A browser',
        '': 'A browser',
    }
    for agent, name in cases.items():
        assert browser_name(agent) == name, agent


def test_old_browser_key_names_are_shortened(tmp_path) -> None:
    from docket_server.app import create_app
    from docket_server.store import Store

    store = Store(tmp_path / 'd.sqlite3')
    barry = store.add_person('barry')
    old = store.add_key(barry, 'browser (Cloudflare Access): Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
                        'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/27.2 Safari/605.1.15', 'client', {'see'}, 'dkc_a')
    kept = store.add_key(barry, 'browser: the hall dashboard', 'client', {'see'}, 'dkc_b')
    store.close()
    store = create_app(tmp_path / 'd.sqlite3').state.store
    assert store.key_row(old)['label'] == 'Safari on Mac'
    assert store.key_row(kept)['label'] == 'browser: the hall dashboard', "a person's own name is kept"


def test_brave_is_known_by_the_brands_it_sends() -> None:
    from docket_server.app import browser_name

    agent = ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) '
             'Chrome/154.0.0.0 Safari/537.36')
    assert browser_name(agent, '"Brave";v="154", "Chromium";v="154", "Not_A Brand";v="24"') == 'Brave on Mac'
    assert browser_name(agent, '"Google Chrome";v="154", "Chromium";v="154"') == 'Chrome on Mac'
