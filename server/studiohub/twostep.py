"""Two-step sign-in and passkeys (iteration F9). The codes and WebAuthn checks are
studioapps.auth's; this keeps the factors and the half-done sign-ins.

- **Factors:** an authenticator app (one per person) and any number of named passkeys. Ten
  recovery codes come with the first factor and can be made again (the old ones stop working).
- **Signing in:** after the right password, someone with a factor gets a short-lived token
  instead of a session, and finishes with a code, a recovery code or a passkey. Someone the
  account's policy requires to have one, who hasn't, gets a token to set one up first. A passkey
  can also sign in on its own: it is both steps.
- **Policy** (`accounts.mfa_policy`): optional, required for owners and admins, or required for
  everyone. Studio Apps support always needs it.
- **Recovery:** an admin's assisted recovery clears the person's factors, and
  `studiohub reset-2fa <email>` does the same on the server for a locked-out owner.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from studioapps.auth import passkeys, recovery, totp

from .config import Settings
from .db import now
from .ids import new_id
from .tenancy import account_url

STEP_LIFETIME = timedelta(minutes=10)
MAX_ATTEMPTS = 5
ISSUER = "StudioHub"
POLICIES = ("optional", "admins", "everyone")


class StepProblem(Exception):
    """A sign-in step that can't go on; the message says why, in words."""


@dataclass(frozen=True)
class Relying:
    """Who passkeys are for: the address people use for this account."""

    rp_id: str
    origin: str


def relying(settings: Settings, account: sqlite3.Row) -> Relying:
    parts = urlsplit(account_url(settings, account))
    return Relying(parts.hostname or "localhost", f"{parts.scheme}://{parts.netloc}")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


# ------------------------------------------------------------------------------ who needs what


def factors(conn: sqlite3.Connection, user_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM mfa_factors WHERE user_id = ? ORDER BY kind DESC, created_at", (user_id,)
    ).fetchall()


def has_factor(conn: sqlite3.Connection, user_id: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM mfa_factors WHERE user_id = ? LIMIT 1", (user_id,)).fetchone() is not None
    )


def policy(conn: sqlite3.Connection, account_id: str) -> str:
    row = conn.execute("SELECT mfa_policy FROM accounts WHERE id = ?", (account_id,)).fetchone()
    return str(row["mfa_policy"]) if row else "optional"


def required(settings: Settings, conn: sqlite3.Connection, user: sqlite3.Row) -> bool:
    """Whether this person must have a second step, by the account's policy."""
    if settings.support_email and user["email"] == settings.support_email:
        return True
    role = conn.execute("SELECT role FROM account_roles WHERE user_id = ?", (user["id"],)).fetchone()
    wanted = policy(conn, user["account_id"])
    return wanted == "everyone" or (
        wanted == "admins" and role is not None and role["role"] in ("owner", "admin")
    )


def status(settings: Settings, conn: sqlite3.Connection, user: sqlite3.Row) -> dict[str, Any]:
    rows = factors(conn, user["id"])
    left = conn.execute(
        "SELECT COUNT(*) FROM recovery_codes WHERE user_id = ? AND used_at IS NULL", (user["id"],)
    ).fetchone()[0]
    return {
        "authenticator": next(
            (
                {"id": r["id"], "added_at": r["created_at"], "last_used_at": r["last_used_at"]}
                for r in rows
                if r["kind"] == "totp"
            ),
            None,
        ),
        "passkeys": [
            {"id": r["id"], "name": r["name"], "added_at": r["created_at"], "last_used_at": r["last_used_at"]}
            for r in rows
            if r["kind"] == "passkey"
        ],
        "recovery_codes_left": int(left),
        "required": required(settings, conn, user),
        "policy": policy(conn, user["account_id"]),
    }


# ------------------------------------------------------------------------------ half-done sign-ins


def start(
    conn: sqlite3.Connection,
    account_id: str,
    user_id: str | None,
    purpose: str,
    *,
    secret: str = "",
    challenge: str = "",
) -> str:
    token = secrets.token_urlsafe(32)
    at = datetime.now(UTC)
    conn.execute("DELETE FROM login_steps WHERE expires_at < ?", (_iso(at),))
    conn.execute(
        "INSERT INTO login_steps (token_hash, user_id, account_id, purpose, secret, challenge, created_at,"
        " expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (_hash(token), user_id, account_id, purpose, secret, challenge, _iso(at), _iso(at + STEP_LIFETIME)),
    )
    return token


def load(conn: sqlite3.Connection, token: str, *purposes: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM login_steps WHERE token_hash = ?", (_hash(token),)
    ).fetchone()
    if row is None or row["purpose"] not in purposes or row["expires_at"] < _iso(datetime.now(UTC)):
        raise StepProblem("That sign-in has expired. Start again with your password.")
    if row["attempts"] >= MAX_ATTEMPTS:
        raise StepProblem("Too many wrong codes. Start again with your password.")
    return row


def update(conn: sqlite3.Connection, step: sqlite3.Row, **changes: str) -> None:
    for column, value in changes.items():
        if column not in ("secret", "challenge"):
            raise ValueError(column)
        conn.execute(f"UPDATE login_steps SET {column} = ? WHERE token_hash = ?", (value, step["token_hash"]))


def failed(conn: sqlite3.Connection, step: sqlite3.Row) -> None:
    conn.execute("UPDATE login_steps SET attempts = attempts + 1 WHERE token_hash = ?", (step["token_hash"],))


def finish(conn: sqlite3.Connection, step: sqlite3.Row) -> None:
    conn.execute("DELETE FROM login_steps WHERE token_hash = ?", (step["token_hash"],))


# ------------------------------------------------------------------------------ codes


def check_code(conn: sqlite3.Connection, user_id: str, code: str) -> str | None:
    """'authenticator' or 'recovery' if the code is right (and uses it up), else None."""
    for row in factors(conn, user_id):
        if row["kind"] != "totp":
            continue
        step = totp.verify(row["secret"], code, last_step=row["last_step"])
        if step is not None:
            conn.execute(
                "UPDATE mfa_factors SET last_step = ?, last_used_at = ? WHERE id = ?",
                (step, now(), row["id"]),
            )
            return "authenticator"
    unused = conn.execute(
        "SELECT code_hash FROM recovery_codes WHERE user_id = ? AND used_at IS NULL", (user_id,)
    ).fetchall()
    hashes = [r["code_hash"] for r in unused]
    found = recovery.match(code, hashes)
    if found is not None:
        conn.execute(
            "UPDATE recovery_codes SET used_at = ? WHERE user_id = ? AND code_hash = ?",
            (now(), user_id, hashes[found]),
        )
        return "recovery"
    return None


def new_recovery_codes(conn: sqlite3.Connection, user_id: str) -> list[str]:
    """Ten new codes, to show once. The old ones stop working."""
    codes = recovery.generate()
    conn.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user_id,))
    for code in codes:
        conn.execute(
            "INSERT INTO recovery_codes (user_id, code_hash, created_at) VALUES (?, ?, ?)",
            (user_id, recovery.hash_code(code), now()),
        )
    return codes


def _first_factor(conn: sqlite3.Connection, user_id: str) -> list[str] | None:
    """Recovery codes come with the first factor."""
    has_codes = conn.execute("SELECT 1 FROM recovery_codes WHERE user_id = ? LIMIT 1", (user_id,)).fetchone()
    return None if has_codes else new_recovery_codes(conn, user_id)


def authenticator_offer(user: sqlite3.Row, secret: str | None = None) -> dict[str, str]:
    secret = secret or totp.new_secret()
    address = totp.address(secret, user["email"], ISSUER)
    return {
        "secret": secret,
        "grouped": totp.grouped(secret),
        "address": address,
        "qr_svg": totp.qr_svg(address),
    }


def add_authenticator(conn: sqlite3.Connection, user_id: str, secret: str, code: str) -> list[str] | None:
    """Keep the authenticator once its first code is right. Returns new recovery codes if these
    are the person's first."""
    step = totp.verify(secret, code)
    if step is None:
        raise StepProblem("That code isn't right. Check the time on your phone and try the next one.")
    conn.execute("DELETE FROM mfa_factors WHERE user_id = ? AND kind = 'totp'", (user_id,))
    conn.execute(
        "INSERT INTO mfa_factors (id, user_id, kind, name, secret, last_step, created_at, last_used_at)"
        " VALUES (?, ?, 'totp', 'Authenticator app', ?, ?, ?, ?)",
        (new_id("factor"), user_id, secret, step, now(), now()),
    )
    return _first_factor(conn, user_id)


# ------------------------------------------------------------------------------ passkeys


def passkey_options(
    settings: Settings, conn: sqlite3.Connection, account: sqlite3.Row, user: sqlite3.Row
) -> passkeys.Options:
    rp = relying(settings, account)
    existing = [r["credential_id"] for r in factors(conn, user["id"]) if r["kind"] == "passkey"]
    return passkeys.registration_options(
        rp_id=rp.rp_id, rp_name=account["display_name"] or ISSUER, user_id=user["id"],
        user_name=user["email"], display_name=user["name"] or user["email"], existing=existing,
    )  # fmt: skip


def add_passkey(
    settings: Settings,
    conn: sqlite3.Connection,
    account: sqlite3.Row,
    user_id: str,
    challenge: str,
    answer: dict[str, Any],
    name: str,
) -> list[str] | None:
    rp = relying(settings, account)
    try:
        made = passkeys.verify_registration(
            answer=answer, challenge=challenge, rp_id=rp.rp_id, origin=rp.origin
        )
    except passkeys.PasskeyError as exc:
        raise StepProblem(str(exc)) from exc
    if conn.execute("SELECT 1 FROM mfa_factors WHERE credential_id = ?", (made.credential_id,)).fetchone():
        raise StepProblem("That passkey is already added")
    count = conn.execute(
        "SELECT COUNT(*) FROM mfa_factors WHERE user_id = ? AND kind = 'passkey'", (user_id,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO mfa_factors (id, user_id, kind, name, credential_id, public_key, sign_count, created_at)"
        " VALUES (?, ?, 'passkey', ?, ?, ?, ?, ?)",
        (
            new_id("factor"), user_id, (name.strip() or f"Passkey {count + 1}")[:60], made.credential_id,
            made.public_key, made.sign_count, now(),
        ),
    )  # fmt: skip
    return _first_factor(conn, user_id)


def sign_in_options(
    settings: Settings, conn: sqlite3.Connection, account: sqlite3.Row, user_id: str | None
) -> passkeys.Options:
    """With a person (the second step), only their passkeys; without (signing in with a passkey
    alone), any of this account's."""
    allowed = (
        [r["credential_id"] for r in factors(conn, user_id) if r["kind"] == "passkey"] if user_id else None
    )
    return passkeys.authentication_options(rp_id=relying(settings, account).rp_id, allowed=allowed)


def check_passkey(
    settings: Settings,
    conn: sqlite3.Connection,
    account: sqlite3.Row,
    challenge: str,
    answer: dict[str, Any],
    user_id: str | None,
) -> str:
    """Whose passkey answered (their user id), after checking it."""
    try:
        credential = passkeys.credential_of(answer)
    except passkeys.PasskeyError as exc:
        raise StepProblem(str(exc)) from exc
    row = conn.execute(
        "SELECT f.*, u.account_id FROM mfa_factors f JOIN users u ON u.id = f.user_id"
        " WHERE f.kind = 'passkey' AND f.credential_id = ?",
        (credential,),
    ).fetchone()
    if (
        row is None
        or row["account_id"] != account["id"]
        or (user_id is not None and row["user_id"] != user_id)
    ):
        raise StepProblem("That passkey isn't one of yours here")
    rp = relying(settings, account)
    try:
        count = passkeys.verify_authentication(
            answer=answer, challenge=challenge, rp_id=rp.rp_id, origin=rp.origin,
            passkey=passkeys.Passkey(row["credential_id"], row["public_key"], row["sign_count"]),
        )  # fmt: skip
    except passkeys.PasskeyError as exc:
        raise StepProblem(str(exc)) from exc
    conn.execute(
        "UPDATE mfa_factors SET sign_count = ?, last_used_at = ? WHERE id = ?", (count, now(), row["id"])
    )
    return str(row["user_id"])


# ------------------------------------------------------------------------------ taking away


def remove_factor(
    settings: Settings, conn: sqlite3.Connection, user: sqlite3.Row, factor_id: str
) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM mfa_factors WHERE id = ? AND user_id = ?", (factor_id, user["id"])
    ).fetchone()
    if row is None:
        raise StepProblem("There's no such sign-in method")
    others = conn.execute(
        "SELECT COUNT(*) FROM mfa_factors WHERE user_id = ? AND id != ?", (user["id"], factor_id)
    ).fetchone()[0]
    if not others and required(settings, conn, user):
        raise StepProblem("Two-step sign-in is required for you here, so keep at least one way to do it")
    conn.execute("DELETE FROM mfa_factors WHERE id = ?", (factor_id,))
    if not others:
        conn.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user["id"],))
    return row


def clear(conn: sqlite3.Connection, user_id: str) -> int:
    """Every factor and recovery code: assisted recovery and `reset-2fa`. Returns how many went."""
    gone = conn.execute("DELETE FROM mfa_factors WHERE user_id = ?", (user_id,)).rowcount
    conn.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM login_steps WHERE user_id = ?", (user_id,))
    return int(gone)
