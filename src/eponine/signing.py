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
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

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


def signed_text(target: str, item: str, fields: dict[str, Any]) -> str:
    material = {'target': target, 'item': item, **{name: _as_javascript_writes(fields.get(name))
                                                    for name in SIGNED_FIELDS if name not in ('target', 'item')}}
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
