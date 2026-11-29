"""One-time links for invites and password resets.

The link carries a random token; the database keeps only its SHA-256. A link works
once, and a new link of the same kind for the same person replaces any earlier one.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta

from .db import now

__all__ = ["ASSISTED_RESET", "LIFETIMES", "create", "find", "now", "use"]

LIFETIMES = {"invite": timedelta(days=7), "reset": timedelta(hours=2)}
ASSISTED_RESET = timedelta(hours=24)
"""A reset link an admin hands over in person lasts longer than an emailed one."""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def create(conn: sqlite3.Connection, user_id: str, purpose: str, lifetime: timedelta | None = None) -> str:
    token = secrets.token_urlsafe(32)
    moment = datetime.now(UTC)
    conn.execute("DELETE FROM tokens WHERE user_id = ? AND purpose = ?", (user_id, purpose))
    conn.execute(
        "INSERT INTO tokens (token_hash, user_id, purpose, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
        (_hash(token), user_id, purpose, _iso(moment), _iso(moment + (lifetime or LIFETIMES[purpose]))),
    )
    return token


def find(conn: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    """The unused, unexpired link for `token`, with its user and account; None otherwise."""
    row: sqlite3.Row | None = conn.execute(
        "SELECT t.token_hash, t.purpose, t.expires_at, u.id AS user_id, u.email, u.name, u.status,"
        " u.account_id, a.display_name AS account_name"
        " FROM tokens t JOIN users u ON u.id = t.user_id JOIN accounts a ON a.id = u.account_id"
        " WHERE t.token_hash = ? AND t.used_at IS NULL",
        (_hash(token),),
    ).fetchone()
    if row is None or datetime.fromisoformat(row["expires_at"]) < datetime.now(UTC):
        return None
    return row


def use(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("UPDATE tokens SET used_at = ? WHERE token_hash = ?", (now(), _hash(token)))
