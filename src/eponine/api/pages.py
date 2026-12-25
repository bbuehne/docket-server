"""The two pages the server serves, Docket and Eponine's own, and how their files
are named and kept."""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
import functools
import hashlib
import posixpath
import re
from importlib import resources
from pathlib import PurePosixPath
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse, Response

from .server import Server

#: What a page's file is served as, by its ending. No other file is served.
PAGE_TYPES = {
    '.html': 'text/html; charset=utf-8',
    '.js': 'text/javascript; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.webmanifest': 'application/manifest+json; charset=utf-8',
    '.svg': 'image/svg+xml',
    '.ttf': 'font/ttf',
}

#: The page runs only its own script and talks only to this server. No inline
#: script or style, no frames, no forms posted elsewhere: item text that got
#: through as markup still could not run or leave.
PAGE_HEADERS = {
    'Content-Security-Policy': (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; font-src 'self'; "
        "manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'X-Frame-Options': 'DENY',
    'Cache-Control': 'no-cache',
}


@functools.cache
def page_files() -> dict[str, bytes]:
    """The pages' files as they are kept, each by its path under page/: the
    list of what may be served, so no path in a request reaches the disk."""
    found: dict[str, bytes] = {}

    def look(folder: Any, under: str) -> None:
        for entry in folder.iterdir():
            if entry.is_dir():
                look(entry, f'{under}{entry.name}/')
            elif PurePosixPath(entry.name).suffix in PAGE_TYPES:
                # The same bytes, so the same addresses, whatever line
                # endings a checkout gave a file of text.
                there = entry.read_bytes()
                found[under + entry.name] = there if entry.name.endswith('.ttf') else there.replace(b'\r\n', b'\n')

    look(resources.files('eponine').joinpath('page'), '')
    return found


def page_stamp(name: str) -> str:
    return hashlib.sha256(page_bytes(name)).hexdigest()[:12]


def page_imports(name: str) -> list[str]:
    """The scripts a script imports, by their paths under page/."""
    text = page_files()[name].decode('utf-8')
    return [posixpath.normpath(posixpath.join(posixpath.dirname(name), found))
            for found in re.findall(r"^import [^;]*?'(\.[^']+)';", text, re.MULTILINE)]


@functools.cache
def page_bytes(name: str) -> bytes:
    """A file as it is served. Every script, stylesheet and font is named with
    a fingerprint of its contents, and what a script imports, or a stylesheet
    points to, is named in it the same way: so a change anywhere gives new addresses all the way up, no
    cache can mix two versions, and each address can be kept for good."""
    if name.endswith('.ttf'):
        return page_files()[name]
    text = page_files()[name].decode('utf-8')
    if name.endswith('.css'):
        def pointed(found: re.Match[str]) -> str:
            return f"url('{found[1]}?v={page_stamp(posixpath.normpath(posixpath.join(posixpath.dirname(name), found[1])))}')"

        text = re.sub(r"url\('(\.[^']+)'\)", pointed, text)
    elif name.endswith('.js'):
        def stamped(found: re.Match[str]) -> str:
            path = posixpath.normpath(posixpath.join(posixpath.dirname(name), found[2]))
            return f"{found[1]}{found[2]}?v={page_stamp(path)}';"

        text = re.sub(r"(^import [^;]*?')(\.[^']+)';", stamped, text, flags=re.MULTILINE)
    elif name.endswith('.html'):
        text = re.sub(r'<!-- include (\S+) -->\n', lambda found: page_files()[found[1]].decode('utf-8'), text)

        def ahead(found: re.Match[str]) -> str:
            # Every script the page will need, asked for at once: else each
            # is found only when the one importing it has arrived.
            needed: list[str] = []
            waiting = page_imports(found[1])
            while waiting:
                path = waiting.pop(0)
                if path not in needed:
                    needed.append(path)
                    waiting += page_imports(path)
            return ''.join(f'<link rel="modulepreload" href="/docket/{path}">\n' for path in needed) + found[0]

        text = re.sub(r'<script type="module" src="/docket/([^"]+)"></script>', ahead, text)
        text = re.sub(r'"/docket/([^"]+\.(?:js|css))"', lambda found: f'"/docket/{found[1]}?v={page_stamp(found[1])}"', text)
    return text.encode('utf-8')


def with_files(address: str | None, pages: str | None = None) -> dict[str, str]:
    """The pages' headers, letting them also show files Havresac holds: only
    pictures, recordings, documents in a frame and what it says of them, never
    a script of its. What tools' own pages may do is said on them."""
    if address is None:
        return PAGE_HEADERS
    policy = PAGE_HEADERS['Content-Security-Policy']
    for what in ('connect-src', 'img-src'):
        policy = policy.replace(f"{what} 'self'", f"{what} 'self' {address}")
    return {**PAGE_HEADERS, 'Content-Security-Policy': f'{policy}; media-src {address}; frame-src {' '.join(filter(None, (address, pages)))}'}


def page_file(name: str, version: str | None = None, headers: dict[str, str] = PAGE_HEADERS) -> Response:
    if version is not None and version == page_stamp(name):
        # This address will only ever mean these contents.
        headers = {**headers, 'Cache-Control': 'public, max-age=31536000, immutable'}
    return Response(page_bytes(name), media_type=PAGE_TYPES[PurePosixPath(name).suffix], headers=headers)


def add(app: FastAPI, server: Server) -> None:
    @app.get('/', include_in_schema=False)
    def home() -> RedirectResponse:
        return RedirectResponse('/docket', status_code=307)

    @app.get('/docket', include_in_schema=False)
    def docket_page() -> Response:
        return page_file('docket/index.html', headers=with_files(*((server.files.address, server.files.pages) if server.files else (None,))))

    @app.get('/docket/connect', include_in_schema=False)
    @app.get('/docket/keys', include_in_schema=False)
    def account_page() -> Response:
        return page_file('account/index.html')

    @app.get('/docket/{name:path}', include_in_schema=False)
    def page_asset(name: str, v: str | None = None) -> Response:
        if name not in page_files() or name.endswith('.html'):
            raise HTTPException(404, 'no such file')
        return page_file(name, v)
