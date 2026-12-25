"""The two pages the server serves, Docket and Eponine's own: locked down, never
turning an item's text into markup, and kept apart from each other."""

from __future__ import annotations

import re
from pathlib import Path

import httpx2
from fastapi.testclient import TestClient

from eponine.api.pages import page_bytes, page_files, page_imports
from eponine.app import create_app

SCRIPTS = sorted(name for name in page_files() if name.endswith('.js'))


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

        for name, kind in [('docket/main.js', 'text/javascript'), ('account/main.js', 'text/javascript'),
                           ('shared/base.css', 'text/css'),
                           ('manifest.webmanifest', 'application/manifest+json'), ('icon.svg', 'image/svg+xml'),
                           ('sw.js', 'text/javascript')]:
            served = http.get(f'/docket/{name}')
            assert served.status_code == 200, name
            assert served.headers['content-type'].startswith(kind), name
            assert 'content-security-policy' in served.headers, name


def test_only_the_pages_own_files_are_served(tmp_path) -> None:
    with TestClient(create_app(tmp_path / 'docket.sqlite3')) as http:
        for path in ['/docket/docket/index.html', '/docket/shared/signin.html', '/docket/app.py', '/docket/..%2Fapp.py',
                     '/docket/%2e%2e/store.py', '/docket/shared/..%2f..%2fapp.py', '/docket/shared//dom.js',
                     '/docket/nothing.js', '/docket/shared/', '/docket/shared']:
            assert http.get(path).status_code == 404, path


def test_the_page_scripts_never_build_markup_from_text() -> None:
    for name in SCRIPTS:
        script = page_bytes(name).decode('utf-8')
        for sink in ['innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval(', 'new Function',
                     'setAttribute(\'href', '.href =', 'window.open', 'location.assign', 'srcdoc', 'import(']:
            assert sink not in script, f'{name}: {sink}'
    # No inline handlers or scripts in a page itself: the policy would block them anyway.
    for name in ('docket/index.html', 'account/index.html'):
        page = page_bytes(name).decode('utf-8')
        assert not re.search(r'\son[a-z]+\s*=', page)
        assert '<script>' not in page and '<style' not in page and '<!--' not in page


def test_a_font_is_served_whole_with_its_licence_kept_beside_it(tmp_path) -> None:
    import eponine

    fonts = Path(eponine.__file__).parent / 'page' / 'shared' / 'fonts'
    found = sorted(fonts.glob('*.ttf'))
    assert [one.stem for one in found] == ['bricolage-grotesque', 'hanken-grotesk']
    with TestClient(create_app(tmp_path / 'docket.sqlite3')) as http:
        assert "font-src 'self'" in http.get('/docket').headers['content-security-policy']
        for one in found:
            served = http.get(f'/docket/shared/fonts/{one.name}')
            assert served.headers['content-type'] == 'font/ttf' and served.content == one.read_bytes()
            assert 'SIL Open Font License' in (fonts / f'{one.stem}-OFL.txt').read_text(encoding='utf-8')


def test_docket_and_eponines_own_pages_are_kept_apart() -> None:
    """Docket could be served from somewhere else: it uses nothing of the
    account pages, nor they of it. Both use what is shared, which uses neither."""
    may = {'shared': {'shared'}, 'account': {'account', 'shared'}, 'docket': {'docket', 'shared'}}
    for name in SCRIPTS:
        if name == 'sw.js':
            continue
        for used in page_imports(name):
            assert used in page_files(), f'{name} imports {used}, which is not there'
            assert used.split('/')[0] in may[name.split('/')[0]], f'{name} may not use {used}'


def test_every_script_is_used_by_a_page_and_every_name_it_offers_by_a_script() -> None:
    used: set[str] = set()

    def follow(name: str, above: tuple[str, ...] = ()) -> None:
        assert name not in above, f'scripts import each other in a ring: {above + (name,)}'
        used.add(name)
        for one in page_imports(name):
            follow(one, above + (name,))

    follow('docket/main.js')
    follow('account/main.js')
    assert used | {'sw.js'} == set(SCRIPTS)
    text = {name: page_files()[name].decode('utf-8') for name in SCRIPTS}
    for name in used:
        for offered in re.findall(r'^export (?:async )?(?:function|class|const|let) ([\w$]+)', text[name], re.MULTILINE):
            takers = [other for other in used if name in page_imports(other)
                      and re.search(r'^import \{[^}]*(?<![\w$])' + re.escape(offered) + r'(?![\w$])', text[other], re.MULTILINE)]
            assert takers, f'{name} offers {offered} to nobody'


def test_docket_talks_to_the_server_only_through_calls_any_client_has(tmp_path) -> None:
    from eponine.schema import endpoints

    # The calls for files are described in docs/havresac.md, not the schema.
    known = [re.sub(r'\{[^}]+\}', '*', one['path']) for one in endpoints()] + [
        '/v1/files', '/v1/files/tickets', '/v1/files/templates', '/v1/view']
    for name in SCRIPTS:
        if not name.startswith('docket/'):
            continue
        for path in re.findall(r"[`'\"](/v1/[^`'\"?]*)", page_files()[name].decode('utf-8')):
            asked = re.sub(r'\$\{[^}]+\}', '*', path)
            assert any(asked == one or one.startswith(asked + '/') for one in known), f'{name}: {path}'


def test_each_file_is_named_by_its_contents_and_kept_for_good(tmp_path) -> None:
    import hashlib

    with TestClient(create_app(tmp_path / 'docket.sqlite3')) as http:
        seen: set[str] = set()
        waiting: list[str] = []
        for page in ('/docket', '/docket/keys'):
            served = http.get(page)
            assert served.headers['cache-control'] == 'no-cache', 'the page itself is always asked for again'
            waiting += re.findall(r'"(/docket/[^"]+\.(?:js|css)[^"]*)"', served.text)
        while waiting:
            address = waiting.pop()
            if address in seen:
                continue
            seen.add(address)
            path, _, stamp = address.partition('?v=')
            served = http.get(address)
            assert hashlib.sha256(served.content).hexdigest()[:12] == stamp, address
            assert 'immutable' in served.headers['cache-control'], address
            # Asked for by another name, it may change: never kept.
            assert http.get(path).headers['cache-control'] == 'no-cache'
            assert http.get(f'{path}?v=000000000000').headers['cache-control'] == 'no-cache'
            # What a script imports is named the same way.
            found = re.findall(r"^import [^;]*?'([^']+)';", served.text, re.MULTILINE) if path.endswith('.js') else []
            # So is what a stylesheet points to.
            found += re.findall(r"url\('([^']+)'\)", served.text) if path.endswith('.css') else []
            for one in found:
                assert '?v=' in one, f'{address}: {one}'
                waiting.append(str(httpx2.URL('http://x' + path).join(one)).removeprefix('http://x'))
        assert len(seen) == len(SCRIPTS) - 1 + 3 + 2, 'every script but the service worker, three stylesheets and two fonts'
