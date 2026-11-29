"""The hub's signing keys.

StudioHub signs short-lived tokens for its calls to apps, and apps check them with
the public half (published at /.well-known/jwks.json from iteration 5). Keys are
Ed25519, created on first start in `_hub/keys/`, readable only by the hub's user,
and never baked into an image: every install makes its own.
"""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .config import Settings
from .ids import new_id


@dataclass(frozen=True, slots=True)
class SigningKey:
    kid: str
    private: Ed25519PrivateKey

    @property
    def public(self) -> Ed25519PublicKey:
        return self.private.public_key()

    def jwk(self) -> dict[str, str]:
        raw = self.public.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        x = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
        return {"kty": "OKP", "crv": "Ed25519", "alg": "EdDSA", "use": "sig", "kid": self.kid, "x": x}


def _write_private(path: Path, data: bytes) -> None:
    # Create with 0600 from the start, so the key is never readable by others even briefly.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def _load(path: Path) -> SigningKey:
    key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError(f"{path.name} is not an Ed25519 key")
    return SigningKey(kid=path.stem, private=key)


def signing_keys(settings: Settings) -> list[SigningKey]:
    """All keys, newest first (their IDs sort by creation time)."""
    if not settings.keys_dir.is_dir():
        return []
    return [_load(p) for p in sorted(settings.keys_dir.glob("kid_*.pem"), reverse=True)]


def ensure_signing_key(settings: Settings) -> SigningKey:
    """The current signing key, created if this install has none yet."""
    existing = signing_keys(settings)
    if existing:
        return existing[0]
    settings.keys_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(settings.keys_dir, 0o700)
    key = Ed25519PrivateKey.generate()
    kid = new_id("key")
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    _write_private(settings.keys_dir / f"{kid}.pem", pem)
    return SigningKey(kid=kid, private=key)


def created_at(kid: str) -> datetime:
    """When a key was made: its ID is a ULID, whose first 10 characters are the time."""
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    millis = 0
    for char in kid.removeprefix("kid_")[:10]:
        millis = millis * 32 + alphabet.index(char)
    return datetime.fromtimestamp(millis / 1000, UTC)


def rotate(settings: Settings, *, now: datetime | None = None) -> SigningKey | None:
    """Make a new key when the newest is older than `key_max_age_days`, and remove keys older
    than twice that, always keeping the newest two so tokens signed just before a rotation
    still check. Returns the new key, if one was made."""
    moment = now or datetime.now(UTC)
    age = timedelta(days=settings.key_max_age_days)
    keys = signing_keys(settings)
    made = None
    if not keys or moment - created_at(keys[0].kid) >= age:
        settings.keys_dir.mkdir(parents=True, exist_ok=True)
        key = Ed25519PrivateKey.generate()
        kid = new_id("key")
        # The newest key is the one whose ID sorts last. Two IDs made in the same millisecond
        # sort by their random part, so make sure the new one really comes after the old one.
        while keys and kid <= keys[0].kid:
            kid = new_id("key")
        pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        _write_private(settings.keys_dir / f"{kid}.pem", pem)
        made = SigningKey(kid=kid, private=key)
        keys = signing_keys(settings)
    for old in keys[2:]:
        if moment - created_at(old.kid) >= 2 * age:
            (settings.keys_dir / f"{old.kid}.pem").unlink(missing_ok=True)
    return made
