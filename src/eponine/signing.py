"""Signed responses: so a server can relay a person's answers but not forge them.

Each device that answers holds an ECDSA P-256 key pair of its own; the
private key never leaves the device (in a browser, WebCrypto keeps it
unexportable). It registers the public key here and signs every response it
sends. The server checks the signature, which catches a client's mistakes,
then relays the signed text and the signature untouched. The session checks
them itself against keys its person approved there, on first sight of each
(trust on first use): the server can't add a key a session will trust.

What is signed is the text `signed_text` makes: the response's own fields as
JSON, keys sorted, no spaces, UTF-8. A client must make the same bytes. It
carries a nonce, so a session can refuse the same signed answer twice.

It may also carry `asked`: a digest of the question as the device showed it
(`asked_digest`). The session compares that with its own question, so a server
that showed the person other words is found out. And it may carry `origin`:
an id the session made for itself, so an answer signed for one session is no
answer to another, whatever id the server gave it. The files under `schema/`
hold worked examples of all three, for clients in other languages.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

import rfc8785
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

#: The fields a signature covers, in the order nothing depends on (keys are sorted).
SIGNED_FIELDS = ('target', 'item', 'itemRevision', 'action', 'client', 'choices', 'text', 'isDone',
                 'isDeferred', 'group', 'asCorrection', 'sentAt', 'nonce')


def b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def public_key_of(text: str) -> ec.EllipticCurvePublicKey:
    """A P-256 public key from its raw, uncompressed form (65 bytes,
    base64url), as WebCrypto exports it with exportKey('raw')."""
    raw = b64decode(text)
    if len(raw) != 65 or raw[0] != 4:
        raise ValueError('a signing key is a raw, uncompressed P-256 point: 65 bytes starting 04')
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)


def fingerprint_of(text: str) -> str:
    """What a person compares between a device and a session: the first 80
    bits of the key's SHA-256, in five groups of four."""
    digest = hashlib.sha256(b64decode(text)).hexdigest().upper()[:20]
    return '-'.join(digest[at:at + 4] for at in range(0, 20, 4))


def _as_javascript_writes(value: Any) -> Any:
    """A whole number that arrived as a float is written as JavaScript's
    JSON.stringify writes it (1800000000, not 1800000000.0), so a browser and
    this server make the same bytes."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, list):
        return [_as_javascript_writes(one) for one in value]
    return value


def _as_javascript_reads(value: Any) -> Any:
    """A whole number too large for JavaScript to hold exactly, as the nearest
    one it can: that is what a device was given to show."""
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) >= 2**53:
        return float(value)
    if isinstance(value, list):
        return [_as_javascript_reads(one) for one in value]
    if isinstance(value, dict):
        return {name: _as_javascript_reads(one) for name, one in value.items()}
    return value


def asked_text(item: dict[str, Any]) -> bytes:
    """The words a person answers, in JSON's one canonical form (RFC 8785):
    the item's kind, title and content, which are what its revision counts."""
    words = {'kind': item['kind'], 'title': item['title'], 'content': item.get('content') or {}}
    return rfc8785.dumps(_as_javascript_reads(words))


def asked_digest(item: dict[str, Any]) -> str:
    return hashlib.sha256(asked_text(item)).hexdigest()


def signed_text(target: str, item: str, fields: dict[str, Any]) -> str:
    material = {'target': target, 'item': item, **{name: _as_javascript_writes(fields.get(name))
                                                    for name in SIGNED_FIELDS if name not in ('target', 'item')}}
    if fields.get('asked') is not None:
        # Only when there is one: a device that doesn't send it signs as before.
        material['asked'] = fields['asked']
    if fields.get('origin') is not None:
        material['origin'] = fields['origin']
    return json.dumps(material, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def verifies(public_key: str, text: str, signature: str) -> bool:
    """Whether `signature` (WebCrypto's form: r and s, 32 bytes each,
    base64url) is the device's over `text`."""
    try:
        raw = b64decode(signature)
        if len(raw) != 64:
            return False
        der = encode_dss_signature(int.from_bytes(raw[:32], 'big'), int.from_bytes(raw[32:], 'big'))
        public_key_of(public_key).verify(der, text.encode('utf-8'), ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError):
        return False
