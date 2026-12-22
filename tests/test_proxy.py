"""Running behind a proxy or tunnel: when the server may serve plain HTTP
beyond its own machine, and whose word it takes for a caller's address."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from eponine import main
from eponine.api.signin import SIGN_IN_FAILURES
from eponine.app import create_app


def sign_in_from(http: TestClient, address: str, name: str):
    return http.post('/v1/signin', json={'name': name, 'password': 'wrong password'},
                     headers={'X-Forwarded-For': f'192.0.2.1, {address}'})


@pytest.mark.parametrize('behind_proxy', [True, False])
def test_the_forwarded_address_counts_only_behind_a_proxy(tmp_path, behind_proxy: bool) -> None:
    with TestClient(create_app(tmp_path / 'db.sqlite3', behind_proxy=behind_proxy)) as http:
        for n in range(SIGN_IN_FAILURES):
            assert sign_in_from(http, '203.0.113.7', f'name{n}').status_code == 401
        assert sign_in_from(http, '203.0.113.7', 'another').status_code == 429
        other = sign_in_from(http, '198.51.100.9', 'yet-another').status_code
        # Behind a proxy, a second caller is someone else. Without one, the
        # header is anyone's to write, so it's ignored: both are the same
        # direct caller, and both wait.
        assert other == (401 if behind_proxy else 429)


def test_plain_http_beyond_this_machine_needs_the_proxy_said(tmp_path, capsys, monkeypatch) -> None:
    started = []
    monkeypatch.setattr('uvicorn.run', lambda app, **kwargs: started.append(kwargs))
    monkeypatch.delenv('EPONINE_BEHIND_PROXY', raising=False)
    db = str(tmp_path / 'db.sqlite3')
    assert main(['--db', db, 'serve', '--host', '0.0.0.0', '--port', '0']) == 1
    assert '--behind-proxy' in capsys.readouterr().err
    assert started == []

    assert main(['--db', db, 'serve', '--host', '0.0.0.0', '--port', '0', '--behind-proxy']) == 0
    assert started[-1]['host'] == '0.0.0.0'
    assert 'safe only while nothing but the proxy' in capsys.readouterr().err

    monkeypatch.setenv('EPONINE_BEHIND_PROXY', '1')
    assert main(['--db', db, 'serve', '--host', '0.0.0.0', '--port', '0']) == 0
