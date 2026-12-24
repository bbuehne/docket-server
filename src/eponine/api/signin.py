"""Signing a browser in and out: by password, through an identity provider, or by
Cloudflare Access."""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
import secrets
import time
from collections import defaultdict
from typing import Annotated, Any

from fastapi import Cookie, Depends, FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from ..access import AccessUnavailable, HEADER as ACCESS_HEADER
from ..callers import browser_name, is_local, public_base, same_origin
from ..models import Ended, Me, SignedIn, SignInIn, SignInMethods
from ..oidc import OidcUnavailable, STATE_LIFETIME
from ..store import Key
from .server import Server

#: The cookie a signed-in browser holds its key in.
COOKIE = 'docket_key'
#: Knows a browser again when a provider sends it back; signs nobody in.
SIGN_IN_COOKIE = 'docket_signin'

#: How long a browser stays signed in.
BROWSER_DAYS = 30

#: Failed sign-ins allowed per address in SIGN_IN_WINDOW seconds; and per name,
#: from every address together. The second is much higher, and doesn't stop an
#: address its person has signed in from: else anyone could lock anyone out.
SIGN_IN_FAILURES = 10

SIGN_IN_FAILURES_PER_NAME = 100

SIGN_IN_WINDOW = 15 * 60


def add(app: FastAPI, server: Server) -> None:
    store = server.store
    access = server.access
    oidc = server.oidc
    knock = server.knock
    caller = server.caller

    failures: dict[str, list[float]] = defaultdict(list)
    signed_in_from: set[tuple[str, str]] = set()

    @app.post('/v1/signin', response_model=SignedIn)
    def sign_in(body: SignInIn, request: Request, response: Response) -> dict[str, Any]:
        knock(request)
        if not same_origin(request):
            raise HTTPException(403, 'sign in from this server\'s own page')
        name, address = f'name:{body.name.casefold()}', f'address:{server.caller_address(request)}'
        cutoff = time.monotonic() - SIGN_IN_WINDOW
        for who in [who for who, ats in list(failures.items()) if not ats or ats[-1] <= cutoff]:
            failures.pop(who, None)  # Names and addresses tried long ago aren't kept.
        for who, most in ((name, SIGN_IN_FAILURES_PER_NAME), (address, SIGN_IN_FAILURES)):
            recent = [at for at in failures.get(who, ()) if at > cutoff]
            if len(recent) >= most and not (who == name and (name, address) in signed_in_from):
                raise HTTPException(429, 'too many failed sign-ins: wait a while and try again')
        person = store.person_for_password(body.name, body.password)
        if person is None:
            for who in (name, address):
                failures[who].append(time.monotonic())
            raise HTTPException(401, 'that name and password do not match')
        signed_in_from.add((name, address))
        return open_browser(person, request, response, 'browser')

    @app.get('/v1/signin/methods', response_model=SignInMethods)
    def sign_in_methods() -> dict[str, Any]:
        return {'password': True, 'access': access is not None, 'oidc': None if oidc is None else oidc.name}

    @app.get('/v1/signin/oidc', include_in_schema=False)
    def sign_in_with_oidc(request: Request, docket_signin: Annotated[str | None, Cookie()] = None) -> RedirectResponse:
        """Sends the browser to the provider to sign in, with a cookie to know
        it by when it comes back. One it already has serves, so signing in
        from two tabs works."""
        knock(request)
        if oidc is None:
            raise HTTPException(404, 'this server does not sign in through an identity provider')
        browser = docket_signin or secrets.token_urlsafe(24)
        try:
            where = oidc.start(f'{public_base(request)}/v1/signin/oidc/callback', browser)
        except OidcUnavailable:
            return RedirectResponse('/docket?signin=provider-unavailable', status_code=303)
        leaving = RedirectResponse(where, status_code=302)
        # Lax, not strict: the provider's site sends the browser back.
        leaving.set_cookie(SIGN_IN_COOKIE, browser, max_age=int(STATE_LIFETIME), httponly=True, samesite='lax',
                           secure=not is_local(request), path='/v1/signin/oidc')
        return leaving

    @app.get('/v1/signin/oidc/callback', include_in_schema=False)
    def oidc_callback(request: Request, state: str = '', code: str = '',
                      docket_signin: Annotated[str | None, Cookie()] = None) -> RedirectResponse:
        """Where the provider sends the browser back. Whatever happens, it
        lands on the docket page, with a word on what went wrong, if anything:
        never anywhere the request names."""
        knock(request)
        if oidc is None:
            raise HTTPException(404, 'this server does not sign in through an identity provider')
        try:
            email = oidc.finish(state, code, docket_signin or '')
        except OidcUnavailable:
            return RedirectResponse('/docket?signin=provider-unavailable', status_code=303)
        if email is None:
            return RedirectResponse('/docket?signin=failed', status_code=303)
        person = store.person_by_email(email)
        if person is None:
            return RedirectResponse('/docket?signin=unknown-email', status_code=303)
        landing = RedirectResponse('/docket', status_code=303)
        open_browser(person, request, landing, f'browser ({oidc.name})')
        return landing

    @app.post('/v1/signin/access', response_model=SignedIn)
    def sign_in_with_access(request: Request, response: Response) -> dict[str, Any]:
        """Signs the browser in as whoever Cloudflare Access already signed
        in, once their token is checked."""
        knock(request)
        if access is None:
            raise HTTPException(404, 'this server does not use Cloudflare Access')
        if not same_origin(request):
            raise HTTPException(403, 'sign in from this server\'s own page')
        token = request.headers.get(ACCESS_HEADER)
        if not token:
            raise HTTPException(401, 'no Cloudflare Access token came with this request')
        try:
            email = access.email_of(token)
        except AccessUnavailable:
            raise HTTPException(503, 'Cloudflare Access\'s keys could not be read just now: try again shortly') from None
        if email is None:
            raise HTTPException(401, 'the Cloudflare Access token did not check out')
        person = store.person_by_email(email)
        if person is None:
            raise HTTPException(403, f'Cloudflare Access signed you in as {email}, but nobody here has that email. '
                                     f'The server\'s admin can add it: eponine person email NAME {email}')
        return open_browser(person, request, response, 'browser (Cloudflare Access)')

    def open_browser(person: Any, request: Request, response: Response, kind: str) -> dict[str, Any]:
        """Gives a signed-in browser a key of its own, in a cookie."""
        secret = 'dkc_' + secrets.token_urlsafe(32)
        expires_at = store.now() + BROWSER_DAYS * 86400
        label = browser_name(request.headers.get('user-agent') or '', request.headers.get('sec-ch-ua') or '')
        key_id = store.add_key(person['id'], label, 'client', {'see', 'answer'}, secret, expires_at=expires_at)
        store.audit('signin', person_id=person['id'], key_id=key_id, detail={'how': kind})
        response.set_cookie(COOKIE, secret, max_age=BROWSER_DAYS * 86400, httponly=True, samesite='strict',
                            secure=not is_local(request), path='/')
        return {'person': person['name'], 'expiresAt': expires_at}

    @app.post('/v1/signout', response_model=Ended)
    def sign_out(request: Request, response: Response,
                 docket_key: Annotated[str | None, Cookie()] = None) -> dict[str, Any]:
        if docket_key and not same_origin(request):
            raise HTTPException(403, 'sign out from this server\'s own page')
        if docket_key:
            store.revoke_key_secret(docket_key)
        response.delete_cookie(COOKIE, path='/', httponly=True, samesite='strict', secure=not is_local(request))
        return {'ended': True}

    @app.get('/v1/me', response_model=Me)
    def me(key: Annotated[Key, Depends(caller)]) -> dict[str, Any]:
        person = store.person(key.person_id)
        return {'person': person['name'] if person else '', 'label': key.label, 'kind': key.kind,
                'scopes': sorted(key.scopes), 'expiresAt': key.expires_at}
