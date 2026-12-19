"""The command line: what `serve` does before it starts listening."""

from __future__ import annotations

import socket

import pytest

import docket_server
from docket_server import DEFAULT_PORT, default_port, is_free, main


def test_the_default_port_stays_clear_of_8765() -> None:
    assert DEFAULT_PORT != 8765


def test_the_port_comes_from_the_environment_when_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv('DOCKET_SERVER_PORT', raising=False)
    assert default_port() == DEFAULT_PORT
    monkeypatch.setenv('DOCKET_SERVER_PORT', '18765')
    assert default_port() == 18765
    for bad in ('http', '0', '70000', '-1'):
        monkeypatch.setenv('DOCKET_SERVER_PORT', bad)
        assert default_port() is None


def test_a_port_another_program_listens_on_is_seen_as_taken() -> None:
    # Held as an ordinary listener, as another program might hold it: without asking for
    # the port alone, Windows would let a second bind through.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as other:
        other.bind(('127.0.0.1', 0))
        other.listen()
        port = other.getsockname()[1]
        assert not is_free('127.0.0.1', port)
    assert is_free('127.0.0.1', port)


def test_serve_refuses_a_taken_port_in_words(tmp_path, capsys: pytest.CaptureFixture[str],
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    started = []
    monkeypatch.setattr('uvicorn.run', lambda *args, **kwargs: started.append(kwargs))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as other:
        other.bind(('127.0.0.1', 0))
        other.listen()
        port = other.getsockname()[1]
        assert main(['--db', str(tmp_path / 'db.sqlite3'), 'serve', '--port', str(port)]) == 1
    assert f'Port {port} on 127.0.0.1 is already in use' in capsys.readouterr().err
    assert started == []


def test_serve_refuses_a_port_setting_that_is_not_a_number(tmp_path, capsys: pytest.CaptureFixture[str],
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('uvicorn.run', lambda *args, **kwargs: pytest.fail('should not start'))
    monkeypatch.setenv('DOCKET_SERVER_PORT', 'eighty')
    assert main(['--db', str(tmp_path / 'db.sqlite3'), 'serve']) == 1
    assert 'not a port number' in capsys.readouterr().err


def test_serve_starts_on_the_port_it_was_given(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    started = []
    monkeypatch.setattr('uvicorn.run', lambda app, **kwargs: started.append(kwargs))
    monkeypatch.setenv('DOCKET_SERVER_PORT', '0')  # refused: falls to --port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(('127.0.0.1', 0))
        free = probe.getsockname()[1]
    assert main(['--db', str(tmp_path / 'db.sqlite3'), 'serve', '--port', str(free)]) == 0
    assert started[0]['port'] == free and started[0]['host'] == '127.0.0.1'
    assert docket_server.DEFAULT_PORT == 7390
