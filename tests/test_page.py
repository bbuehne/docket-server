"""The docket page: served by the server itself, locked down, and never turning
an item's text into markup."""

from __future__ import annotations

import re
from importlib import resources

from fastapi.testclient import TestClient

from docket_server.app import create_app


def test_the_page_and_its_files_are_served_with_strict_headers(tmp_path) -> None:
    with TestClient(create_app(tmp_path / 'docket.sqlite3')) as http:
        home = http.get('/', follow_redirects=False)
        assert home.status_code == 307 and home.headers['location'] == '/docket'

        connect = http.get('/docket/connect')
        assert connect.status_code == 200 and 'connect-form' in connect.text
        assert "default-src 'none'" in connect.headers['content-security-policy']
        settings = http.get('/docket/keys')
        assert settings.status_code == 200 and 'key-form' in settings.text
        assert "default-src 'none'" in settings.headers['content-security-policy']

        page = http.get('/docket')
        assert page.status_code == 200
        assert page.headers['content-type'].startswith('text/html')
        policy = page.headers['content-security-policy']
        assert "script-src 'self'" in policy and "default-src 'none'" in policy
        assert "frame-ancestors 'none'" in policy and "'unsafe-inline'" not in policy
        assert page.headers['x-content-type-options'] == 'nosniff'
        assert page.headers['referrer-policy'] == 'no-referrer'

        for name, kind in [('app.js', 'text/javascript'), ('style.css', 'text/css'),
                           ('manifest.webmanifest', 'application/manifest+json'), ('icon.svg', 'image/svg+xml'),
                           ('sw.js', 'text/javascript')]:
            served = http.get(f'/docket/{name}')
            assert served.status_code == 200, name
            assert served.headers['content-type'].startswith(kind), name
            assert 'content-security-policy' in served.headers, name


def test_only_the_pages_own_files_are_served(tmp_path) -> None:
    with TestClient(create_app(tmp_path / 'docket.sqlite3')) as http:
        for path in ['/docket/index.html', '/docket/app.py', '/docket/..%2Fapp.py', '/docket/%2e%2e/store.py',
                     '/docket/nothing.js']:
            assert http.get(path).status_code == 404, path


def test_the_page_script_never_builds_markup_from_text() -> None:
    script = resources.files('docket_server').joinpath('page', 'app.js').read_text(encoding='utf-8')
    for sink in ['innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval(', 'new Function',
                 'setAttribute(\'href', '.href =', 'window.open', 'location.assign', 'srcdoc']:
        assert sink not in script, sink
    # No inline handlers or scripts in the page itself: the policy would block them anyway.
    page = resources.files('docket_server').joinpath('page', 'index.html').read_text(encoding='utf-8')
    assert not re.search(r'\son[a-z]+\s*=', page)
    assert '<script>' not in page and '<style' not in page


def test_the_page_names_its_files_by_their_contents(tmp_path) -> None:
    import hashlib

    with TestClient(create_app(tmp_path / 'docket.sqlite3')) as http:
        page = http.get('/docket').text
        for asset in ('app.js', 'style.css'):
            body = http.get(f'/docket/{asset}').content
            stamp = hashlib.sha256(body).hexdigest()[:12]
            assert f'/docket/{asset}?v={stamp}"' in page, asset
            # The fingerprinted address serves the same file.
            assert http.get(f'/docket/{asset}?v={stamp}').content == body
