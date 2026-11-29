"""First-start housekeeping: the install's identity, signing key and setup token."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import sqlite3

from .config import Settings
from .db import connect, now, transaction
from .keys import ensure_signing_key

log = logging.getLogger("studiohub")


def _setup_token(settings: Settings, conn: sqlite3.Connection) -> None:
    """On a fresh server, make the one-time token the owner needs to set the hub up.

    Until an account exists, the setup pages are open to anyone who finds the server's
    address, so they ask for this token, which only someone with access to the server
    (its console, or the provider's) can read: in the log, and in _hub/setup-token."""
    if not settings.require_setup_token:
        return
    if conn.execute("SELECT 1 FROM accounts").fetchone():
        return
    if conn.execute("SELECT 1 FROM server_state WHERE key = 'setup_token_hash'").fetchone():
        return
    token = "-".join(secrets.token_hex(3) for _ in range(4))
    conn.execute(
        "INSERT INTO server_state (key, value) VALUES ('setup_token_hash', ?)",
        (hashlib.sha256(token.encode()).hexdigest(),),
    )
    path = settings.hub_dir / "setup-token"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(token + "\n")
    log.warning("StudioHub setup token: %s  (also in %s)", token, path)


def setup_token_required(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute("SELECT 1 FROM server_state WHERE key = 'setup_token_hash'").fetchone())


def setup_token_ok(conn: sqlite3.Connection, token: str | None) -> bool:
    row = conn.execute("SELECT value FROM server_state WHERE key = 'setup_token_hash'").fetchone()
    if row is None:
        return True
    given = hashlib.sha256((token or "").strip().lower().encode()).hexdigest()
    return hmac.compare_digest(given, row["value"])


def setup_done(settings: Settings, conn: sqlite3.Connection) -> None:
    """The owner exists: the token has done its job (call inside a transaction)."""
    conn.execute("DELETE FROM server_state WHERE key = 'setup_token_hash'")
    (settings.hub_dir / "setup-token").unlink(missing_ok=True)


def prepare(settings: Settings) -> str:
    """Make sure the install row and a signing key exist. Returns the install ID."""
    conn = connect(settings.database_path)
    try:
        with transaction(conn):
            row = conn.execute("SELECT install_id FROM install WHERE id = 1").fetchone()
            if row is None:
                install_id = "hub_" + secrets.token_hex(8)
                conn.execute(
                    "INSERT INTO install (id, install_id, created_at) VALUES (1, ?, ?)", (install_id, now())
                )
            else:
                install_id = row["install_id"]
            _setup_token(settings, conn)
    finally:
        conn.close()
    ensure_signing_key(settings)
    return str(install_id)
