"""Signing in through an OpenID Connect provider: Google, Microsoft, or a
company's own identity provider.

The browser goes to the provider, the person signs in there, and the
provider sends the browser back with a one-time code. The server trades the
code for an ID token, straight with the provider, and checks it before
believing a word of it:

- PKCE (S256), so a code caught on its way back is useless to anyone else;
- a `state` used once and only for ten minutes, so a sign-in can't be started
  by another site;
- the ID token's signature, against the provider's published keys (from its
  own discovery document, never from the token), with the algorithms it says
  it signs with;
- its issuer, its audience (this server's client id), its expiry, and the
  nonce sent with this sign-in;
- an email the provider says it verified. That email is the person.

The client secret is read from EPONINE_OIDC_SECRET only, never from a command
line, where the shell's history would keep it.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import jwt

#: How long a sign-in may take from leaving for the provider to coming back.
STATE_LIFETIME = 600
LEEWAY = 60


class OidcUnavailable(Exception):
    """The provider could not be reached, or answered nonsense."""


def _fetch_json(url: str, form: dict[str, str] | None = None) -> dict[str, Any]:
    data = None if form is None else urllib.parse.urlencode(form).encode('ascii')
    request = urllib.request.Request(url, data=data, headers={'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:  # noqa: S310 - https, from configuration
            given = json.load(answer)
    except (OSError, ValueError) as error:
        raise OidcUnavailable(f'{urllib.parse.urlsplit(url).hostname}: {error}') from error
    if not isinstance(given, dict):
        raise OidcUnavailable(f'{urllib.parse.urlsplit(url).hostname} did not answer with a JSON object')
    return given


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


@dataclass
class OidcProvider:
    """One provider. `fetch` and `keys` may be replaced for tests: `fetch`
    reads JSON from a URL (posting a form when given one), `keys` finds the
    public key an ID token was signed with."""

    issuer: str
    client_id: str
    client_secret: str
    name: str = 'your identity provider'
    fetch: Callable[..., dict[str, Any]] = _fetch_json
    keys: Callable[[str], Any] | None = None
    now: Callable[[], float] = time.time
    _discovery: dict[str, Any] | None = field(default=None, init=False, repr=False)
    _pending: dict[str, dict[str, Any]] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        self.issuer = self.issuer.rstrip('/')
        if not self.issuer.startswith('https://'):
            raise ValueError('an OpenID Connect issuer is an https:// address')
        if not self.client_id or not self.client_secret:
            raise ValueError('an OpenID Connect provider needs a client id and secret')

    def discovery(self) -> dict[str, Any]:
        if self._discovery is None:
            found = self.fetch(f'{self.issuer}/.well-known/openid-configuration')
            if found.get('issuer', '').rstrip('/') != self.issuer:
                raise OidcUnavailable('the provider names a different issuer than the one configured')
            for needed in ('authorization_endpoint', 'token_endpoint', 'jwks_uri'):
                if not str(found.get(needed, '')).startswith('https://'):
                    raise OidcUnavailable(f'the provider gives no https {needed}')
            self._discovery = found
            if self.keys is None:
                client = jwt.PyJWKClient(found['jwks_uri'], lifespan=300, timeout=10)
                self.keys = lambda token: client.get_signing_key_from_jwt(token).key
        return self._discovery

    def start(self, redirect_uri: str, browser: str) -> str:
        """Where to send the browser to sign in. `browser` is a secret only that
        browser holds: the return counts only from the same one, so nobody can
        have someone else's browser finish a sign-in they began."""
        found = self.discovery()
        self._forget_stale()
        state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        self._pending[state] = {'nonce': nonce, 'verifier': verifier, 'redirect_uri': redirect_uri,
                                'browser': browser, 'until': self.now() + STATE_LIFETIME}
        query = urllib.parse.urlencode({
            'response_type': 'code', 'client_id': self.client_id, 'redirect_uri': redirect_uri,
            'scope': 'openid email', 'state': state, 'nonce': nonce,
            'code_challenge': _b64(hashlib.sha256(verifier.encode('ascii')).digest()),
            'code_challenge_method': 'S256',
        })
        return f'{found["authorization_endpoint"]}?{query}'

    def finish(self, state: str, code: str, browser: str) -> str | None:
        """The verified email of whoever signed in, or None when anything about
        the return doesn't check out. Raises OidcUnavailable when the provider
        can't be reached."""
        self._forget_stale()
        pending = self._pending.pop(state, None)
        if pending is None or not code or not secrets.compare_digest(pending['browser'].encode(), browser.encode()):
            return None
        found = self.discovery()
        tokens = self.fetch(found['token_endpoint'], {
            'grant_type': 'authorization_code', 'code': code, 'redirect_uri': pending['redirect_uri'],
            'client_id': self.client_id, 'client_secret': self.client_secret, 'code_verifier': pending['verifier'],
        })
        id_token = tokens.get('id_token')
        if not isinstance(id_token, str):
            return None
        algorithms = [alg for alg in found.get('id_token_signing_alg_values_supported', ['RS256'])
                      if alg in ('RS256', 'RS384', 'RS512', 'ES256', 'ES384', 'PS256')] or ['RS256']
        assert self.keys is not None
        try:
            claims = jwt.decode(id_token, self.keys(id_token), algorithms=algorithms, audience=self.client_id,
                                issuer=found['issuer'], leeway=LEEWAY,
                                options={'require': ['exp', 'iat', 'iss', 'aud', 'nonce']})
        except jwt.PyJWKClientConnectionError as error:
            raise OidcUnavailable(str(error)) from error
        except jwt.PyJWTError:
            return None
        if claims.get('nonce') != pending['nonce']:
            return None
        email = claims.get('email')
        if not isinstance(email, str) or '@' not in email or claims.get('email_verified') is not True:
            return None
        return email.strip()

    def _forget_stale(self) -> None:
        now = self.now()
        for state in [state for state, pending in self._pending.items() if pending['until'] < now]:
            del self._pending[state]
