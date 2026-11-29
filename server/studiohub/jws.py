"""Compact JWS with Ed25519 (EdDSA): how the hub signs its calls to apps.

Kept tiny on purpose, with no JWT library: one algorithm, the claims the hub uses, and
strict checks. Apps verify with the public keys at /.well-known/jwks.json.
"""

from __future__ import annotations

import base64
import json
import time
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .keys import SigningKey

LIFETIME_SECONDS = 120


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(key: SigningKey, claims: dict[str, Any], *, now: float | None = None) -> str:
    issued = int(now if now is not None else time.time())
    body = {**claims, "iat": issued, "exp": issued + LIFETIME_SECONDS}
    header = {"alg": "EdDSA", "typ": "JWT", "kid": key.kid}
    encoded = [_b64(json.dumps(part, separators=(",", ":")).encode()) for part in (header, body)]
    signing_input = ".".join(encoded)
    return f"{signing_input}.{_b64(key.private.sign(signing_input.encode()))}"


class InvalidToken(ValueError):
    pass


def verify(
    token: str, keys: dict[str, Ed25519PublicKey], *, audience: str, now: float | None = None
) -> dict[str, Any]:
    """The claims of a valid token for `audience`, signed by one of `keys` ({kid: key})."""
    try:
        head, body, signature = token.split(".")
        header = json.loads(_unb64(head))
        claims: dict[str, Any] = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError) as exc:
        raise InvalidToken("malformed token") from exc
    if header.get("alg") != "EdDSA" or header.get("kid") not in keys:
        raise InvalidToken("unknown key or algorithm")
    try:
        keys[header["kid"]].verify(_unb64(signature), f"{head}.{body}".encode())
    except InvalidSignature as exc:
        raise InvalidToken("bad signature") from exc
    moment = now if now is not None else time.time()
    if not isinstance(claims.get("exp"), int) or claims["exp"] < moment - 5:
        raise InvalidToken("expired")
    if claims.get("aud") != audience:
        raise InvalidToken("wrong audience")
    return claims
