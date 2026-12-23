"""Signing in through Cloudflare Access: what a token must be to count."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from eponine import main
from eponine.access import AccessGate, AccessUnavailable, team_address
from eponine.app import create_app

TEAM = 'acme'
ISSUER = 'https://acme.cloudflareaccess.com'
AUD = '4714c1358e65fe4b408ad6d432a5f878f08194bdb4752441fd56faefa9b2b6f2'

CLOUDFLARE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
SOMEONE_ELSE = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(key: Any = CLOUDFLARE, algorithm: str = 'RS256', **changes: Any) -> str:
    now = int(time.time())
    claims = {'aud': [AUD], 'email': 'barry@example.com', 'exp': now + 600, 'iat': now, 'nbf': now,
              'iss': ISSUER, 'type': 'app', 'sub': 'a1b2'}
    claims.update(changes)
    claims = {name: value for name, value in claims.items() if value is not None}
    return jwt.encode(claims, key, algorithm=algorithm, headers={'kid': 'k1'})


def gate(keys: Any = None) -> AccessGate:
    return AccessGate(TEAM, AUD, keys=keys or (lambda _token: CLOUDFLARE.public_key()))


def test_a_token_signed_by_the_team_names_its_person() -> None:
    assert gate().email_of(token()) == 'barry@example.com'


@pytest.mark.parametrize(('why', 'bad'), [
    ('signed by another key', lambda: token(key=SOMEONE_ELSE)),
    ('for another application', lambda: token(aud=['some-other-app'])),
    ('from another team', lambda: token(iss='https://evil.cloudflareaccess.com')),
    ('expired', lambda: token(exp=int(time.time()) - 3600, iat=int(time.time()) - 7200, nbf=int(time.time()) - 7200)),
    ('not valid yet', lambda: token(nbf=int(time.time()) + 3600)),
    ('with no expiry', lambda: token(exp=None)),
    ('a service token, which names no email', lambda: token(email=None, common_name='ci-bot.access')),
    ('not a token at all', lambda: 'not.a.token'),
    ('signed with a shared secret instead', lambda: token(key='a shared secret of thirty-two bytes!', algorithm='HS256')),
])
def test_a_token_that_fails_any_check_names_nobody(why: str, bad: Any) -> None:
    assert gate().email_of(bad()) is None, why


def test_a_minute_of_clock_drift_is_forgiven_and_no_more() -> None:
    now = int(time.time())
    assert gate().email_of(token(exp=now - 30, iat=now - 600, nbf=now - 600)) == 'barry@example.com'
    assert gate().email_of(token(exp=now - 120, iat=now - 600, nbf=now - 600)) is None


def test_keys_that_cannot_be_read_are_said_so_not_taken_for_a_bad_token() -> None:
    def unreachable(_token: str) -> Any:
        raise jwt.PyJWKClientConnectionError('no route to host')

    with pytest.raises(AccessUnavailable):
        gate(unreachable).email_of(token())


def test_the_team_is_accepted_however_it_is_written() -> None:
    for written in ('acme', 'acme.cloudflareaccess.com', 'https://acme.cloudflareaccess.com/', 'ACME'):
        assert team_address(written) == ISSUER
    for bad in ('acme.example.com/../evil', 'acme corp', ''):
        with pytest.raises(ValueError):
            team_address(bad)


# -- through the API ---------------------------------------------------------------


@pytest.fixture
def http(tmp_path) -> Iterator[TestClient]:
    app = create_app(tmp_path / 'docket.sqlite3', access=gate())
    store = app.state.store
    barry = store.add_person('barry')
    store.set_email(barry, 'Barry@Example.com')
    store.add_person('dana')
    with TestClient(app) as client:
        yield client


def access_sign_in(http: TestClient, value: str | None, **headers: str):
    given = {} if value is None else {'Cf-Access-Jwt-Assertion': value}
    return http.post('/v1/signin/access', headers={**given, **headers})


def test_a_browser_behind_access_is_signed_in_as_its_person(http: TestClient) -> None:
    answer = access_sign_in(http, token(), **{'User-Agent': 'Safari on a phone'})
    assert answer.status_code == 200, answer.text
    assert answer.json()['person'] == 'barry', 'emails match whatever their letter case'
    cookie = {'Cookie': f'docket_key={answer.cookies.get("docket_key")}'}
    me = http.get('/v1/me', headers=cookie).json()
    assert me['person'] == 'barry' and me['label'] == 'A browser', 'no browser it knows in that user-agent'
    assert me['scopes'] == ['answer', 'see']


def test_access_signs_in_nobody_without_a_good_token_and_a_known_email(http: TestClient) -> None:
    assert access_sign_in(http, None).status_code == 401
    assert access_sign_in(http, token(key=SOMEONE_ELSE)).status_code == 401
    unknown = access_sign_in(http, token(email='stranger@example.com'))
    assert unknown.status_code == 403
    assert 'eponine person email NAME stranger@example.com' in unknown.json()['detail']
    assert access_sign_in(http, token(), Origin='https://evil.example').status_code == 403


def test_access_being_unreachable_is_said_so_and_signs_nobody_in(tmp_path) -> None:
    def unreachable(_token: str) -> Any:
        raise jwt.PyJWKClientConnectionError('no route to host')

    with TestClient(create_app(tmp_path / 'docket.sqlite3', access=gate(unreachable))) as client:
        answer = access_sign_in(client, token())
        assert answer.status_code == 503 and 'try again shortly' in answer.json()['detail']
        assert 'set-cookie' not in answer.headers


def test_without_access_set_up_the_call_is_not_there(tmp_path) -> None:
    with TestClient(create_app(tmp_path / 'docket.sqlite3')) as client:
        assert access_sign_in(client, token()).status_code == 404


def test_the_person_email_command(tmp_path, capsys) -> None:
    db = str(tmp_path / 'db.sqlite3')
    assert main(['--db', db, 'person', 'add', 'barry']) == 0
    assert main(['--db', db, 'person', 'add', 'dana']) == 0
    assert main(['--db', db, 'person', 'email', 'barry', 'barry@example.com']) == 0
    assert main(['--db', db, 'person', 'email', 'dana', 'BARRY@example.com']) == 1
    assert "already barry's" in capsys.readouterr().err
    assert main(['--db', db, 'person', 'email', 'nobody', 'x@example.com']) == 1
    assert main(['--db', db, 'person', 'email', 'dana', 'not an email']) == 1


def test_serve_wants_both_access_settings_or_neither(tmp_path, capsys, monkeypatch) -> None:
    monkeypatch.setattr('uvicorn.run', lambda *args, **kwargs: pytest.fail('should not start'))
    monkeypatch.delenv('EPONINE_ACCESS_TEAM', raising=False)
    monkeypatch.delenv('EPONINE_ACCESS_AUD', raising=False)
    db = str(tmp_path / 'db.sqlite3')
    assert main(['--db', db, 'serve', '--port', '0', '--access-team', 'acme']) == 1
    assert 'needs both' in capsys.readouterr().err
    assert main(['--db', db, 'serve', '--port', '0', '--access-team', 'acme corp', '--access-aud', AUD]) == 1
    assert 'not a Cloudflare One team name' in capsys.readouterr().err
