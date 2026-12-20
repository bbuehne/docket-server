"""Signing in through Cloudflare Access.

When the server sits behind a Cloudflare Access application, Cloudflare has
already signed the person in before any request reaches it, and it sends who
they are in the `Cf-Access-Jwt-Assertion` header: a token signed with the
team's own keys. That header proves nothing until it is checked, so it is
checked here as Cloudflare's documentation requires:

- the signature, with a key from the configured team's published key set,
  chosen by the token's key id (never from an address the token names);
- RS256 only, so a token can't choose a weaker algorithm;
- the issuer, exactly the configured team's address;
- the audience, which must include the configured application's AUD tag;
- expiry and not-before, with a minute's leeway for clock drift.

A token that passes names an email; a person here with that email is the one
signing in. A service token carries no email, so it signs nobody in.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import jwt

#: How far apart Cloudflare's clock and this one may be.
LEEWAY = 60
HEADER = 'cf-access-jwt-assertion'


class AccessUnavailable(Exception):
    """The team's keys could not be fetched: nobody can be checked just now."""


def team_address(team: str) -> str:
    """The team's address, from its name ("acme"), its domain
    ("acme.cloudflareaccess.com") or its address ("https://acme.cloudflareaccess.com")."""
    name = team.strip().removeprefix('https://').removeprefix('http://').rstrip('/')
    name = name.removesuffix('.cloudflareaccess.com')
    if not re.fullmatch(r'[a-z0-9-]+', name, flags=re.IGNORECASE):
        raise ValueError(f'not a Cloudflare One team name: {team!r}')
    return f'https://{name.lower()}.cloudflareaccess.com'


@dataclass
class AccessGate:
    """Checks Access tokens for one team and one application.

    `keys` finds the public key a token was signed with; by default it reads
    the team's published key set, cached for five minutes and read again when
    a token names a key it hasn't seen (Cloudflare rotates them)."""

    team: str
    audience: str
    keys: Callable[[str], Any] | None = None
    issuer: str = field(init=False)

    def __post_init__(self) -> None:
        self.issuer = team_address(self.team)
        if not self.audience.strip():
            raise ValueError('the Access application AUD tag is empty')
        if self.keys is None:
            client = jwt.PyJWKClient(f'{self.issuer}/cdn-cgi/access/certs', lifespan=300, timeout=10)
            self.keys = lambda token: client.get_signing_key_from_jwt(token).key

    def email_of(self, token: str) -> str | None:
        """The email a valid token names; None for any token that fails a
        check, or that names no email. Raises AccessUnavailable when the
        team's keys can't be read."""
        assert self.keys is not None
        try:
            key = self.keys(token)
        except jwt.PyJWKClientConnectionError as error:
            raise AccessUnavailable(str(error)) from error
        except jwt.PyJWTError:
            return None
        try:
            claims = jwt.decode(
                token, key, algorithms=['RS256'], audience=self.audience.strip(), issuer=self.issuer,
                leeway=LEEWAY, options={'require': ['exp', 'iat', 'iss', 'aud']},
            )
        except jwt.PyJWTError:
            return None
        email = claims.get('email')
        return email.strip() if isinstance(email, str) and '@' in email else None
