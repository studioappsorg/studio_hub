"""People who sign in: password hashing, sessions and login throttling.

Adapted from MailStudio's accounts module so every Studio app hashes and
checks passwords the same way.

Passwords are hashed with scrypt (Python's standard library), with a random salt
and parameters stored alongside so they can be raised later without breaking old
hashes. Session tokens are random; the database keeps only their SHA-256, so a
copy of the database can't be used to log in.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .db import now
from .ids import new_id

SESSION_COOKIE = "studio_session"
SESSION_IDLE = timedelta(days=14)
"""A session ends after this long without use."""
SESSION_MAX = timedelta(days=90)
"""…and after this long whatever happens, so a stolen cookie can't live for ever."""
_SEEN_RESOLUTION = timedelta(minutes=5)

# scrypt cost: 2^16 * 8 * 128 bytes = 64 MiB per hash, comfortable on a small VPS.
_N, _R, _P = 2**16, 8, 1
MIN_PASSWORD_LENGTH = 10


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=128 * 1024 * 1024, dklen=32
    )
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def check_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, expected = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            maxmem=256 * 1024 * 1024,
            dklen=32,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, base64.b64decode(expected))


# A real hash to compare against when the email is unknown, so a login attempt
# takes the same time whether or not the account exists.
_DUMMY_HASH = hash_password(secrets.token_hex(8))


def password_problem(password: str, email: str = "") -> str | None:
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Use at least {MIN_PASSWORD_LENGTH} characters."
    if email and password.strip().lower() == email.strip().lower():
        return "Don't use your email address as your password."
    return None


# ---------------------------------------------------------------------------
# Accounts and users

ROLES = ("owner", "admin", "user")
"""Account roles, most access first. "user" was called "member" before 0.3 (design §3.7)."""


def account_role(value: str) -> str:
    """An account role from a request: "member" (before 0.3) still means "user"."""
    return "user" if value == "member" else value


def account_count(conn: sqlite3.Connection) -> int:
    count: int = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    return count


def create_account(conn: sqlite3.Connection, *, username: str, display_name: str, plan: str) -> str:
    account_id = new_id("account")
    conn.execute(
        "INSERT INTO accounts (id, username, display_name, plan, created_at) VALUES (?, ?, ?, ?, ?)",
        (account_id, username, display_name, plan, now()),
    )
    return account_id


def create_user(
    conn: sqlite3.Connection,
    *,
    account_id: str,
    email: str,
    name: str,
    role: str,
    password: str | None,
    user_id: str | None = None,
) -> str:
    """A user with a password is active at once; without one they're invited. `user_id`: one made
    beforehand (new_id("user")), when an app had to hear of them first (invite_options.py)."""
    user_id = user_id or new_id("user")
    conn.execute(
        "INSERT INTO users (id, account_id, email, name, password_hash, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            user_id,
            account_id,
            email,
            name,
            hash_password(password) if password is not None else None,
            "active" if password is not None else "invited",
            now(),
        ),
    )
    conn.execute("INSERT INTO account_roles (user_id, role) VALUES (?, ?)", (user_id, role))
    return user_id


def public_user(row: sqlite3.Row) -> dict[str, Any]:
    return {k: row[k] for k in ("id", "email", "name", "status", "role", "created_at", "last_login_at")}


def public_account(row: sqlite3.Row) -> dict[str, Any]:
    body = {k: row[k] for k in ("id", "username", "display_name", "plan", "delete_after")}
    body["demo_notice"] = dict(row).get("demo_notice") or ""
    return body


_USER_SELECT = "SELECT u.*, r.role FROM users u JOIN account_roles r ON r.user_id = u.id"


def get_user(conn: sqlite3.Connection, user_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(_USER_SELECT + " WHERE u.id = ?", (user_id,)).fetchone()
    return row


def authenticate_password(
    conn: sqlite3.Connection, account_id: str, email: str, password: str
) -> sqlite3.Row | None:
    """The user, when the password is right and they may sign in. Takes the same time
    whether or not the email exists, so it can't be used to find out who has an account."""
    row: sqlite3.Row | None = conn.execute(
        _USER_SELECT + " WHERE u.account_id = ? AND u.email = ?", (account_id, email)
    ).fetchone()
    if row is None or row["password_hash"] is None:
        check_password(password, _DUMMY_HASH)
        return None
    if not check_password(password, row["password_hash"]):
        return None
    return row if row["status"] == "active" else None


# ---------------------------------------------------------------------------
# Sessions


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class Session:
    user_id: str
    account_id: str
    name: str
    email: str
    role: str
    csrf_token: str
    session_id: str = ""


_BROWSERS = (
    ("Edg/", "Edge"),
    ("OPR/", "Opera"),
    ("SamsungBrowser", "Samsung Internet"),
    ("Firefox/", "Firefox"),
    ("Chrome/", "Chrome"),
    ("CriOS", "Chrome"),
    ("FxiOS", "Firefox"),
    ("Safari/", "Safari"),
)
_SYSTEMS = (
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Android", "Android"),
    ("Windows", "Windows"),
    ("Mac OS X", "Mac"),
    ("Macintosh", "Mac"),
    ("CrOS", "Chromebook"),
    ("Linux", "Linux"),
)


def describe_device(user_agent: str) -> str:
    """A browser's user agent in plain words, such as "Chrome on Mac"."""
    browser = next((name for mark, name in _BROWSERS if mark in user_agent), "")
    system = next((name for mark, name in _SYSTEMS if mark in user_agent), "")
    if browser and system:
        return f"{browser} on {system}"
    return browser or system or "Unknown browser"


def start_session(
    conn: sqlite3.Connection, user_id: str, account_id: str, *, ip: str = "", user_agent: str = ""
) -> str:
    """Create a session and return the cookie value."""
    token = secrets.token_urlsafe(32)
    moment = datetime.now(UTC)
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (_iso(moment),))
    conn.execute(
        "INSERT INTO sessions (id, token_hash, user_id, account_id, csrf_token, created_at, expires_at,"
        " last_seen_at, ip, user_agent) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            new_id("session"),
            _token_hash(token),
            user_id,
            account_id,
            secrets.token_urlsafe(24),
            _iso(moment),
            _iso(moment + SESSION_IDLE),
            _iso(moment),
            ip[:64],
            user_agent[:300],
        ),
    )
    conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (_iso(moment), user_id))
    return token


def load_session(conn: sqlite3.Connection, token: str) -> Session | None:
    """The session for a cookie value, extending it while it's in use. Ends when idle for
    SESSION_IDLE, at SESSION_MAX, or as soon as the user is suspended."""
    row = conn.execute(
        "SELECT s.id AS session_id, s.token_hash, s.csrf_token, s.created_at, s.expires_at, s.last_seen_at,"
        " s.account_id,"
        " u.id, u.name, u.email, u.status, r.role"
        " FROM sessions s JOIN users u ON u.id = s.user_id JOIN account_roles r ON r.user_id = u.id"
        " WHERE s.token_hash = ?",
        (_token_hash(token),),
    ).fetchone()
    moment = datetime.now(UTC)
    if row is None or datetime.fromisoformat(row["expires_at"]) < moment or row["status"] != "active":
        return None
    if datetime.fromisoformat(row["last_seen_at"]) < moment - _SEEN_RESOLUTION:
        hard_end = datetime.fromisoformat(row["created_at"]) + SESSION_MAX
        conn.execute(
            "UPDATE sessions SET last_seen_at = ?, expires_at = ? WHERE token_hash = ?",
            (_iso(moment), _iso(min(moment + SESSION_IDLE, hard_end)), row["token_hash"]),
        )
    return Session(
        user_id=row["id"],
        account_id=row["account_id"],
        name=row["name"],
        email=row["email"],
        role=row["role"],
        csrf_token=row["csrf_token"],
        session_id=row["session_id"] or "",
    )


def list_sessions(conn: sqlite3.Connection, user_id: str) -> list[dict[str, Any]]:
    """A person's signed-in devices, most recently used first."""
    rows = conn.execute(
        "SELECT id, created_at, last_seen_at, ip, user_agent FROM sessions"
        " WHERE user_id = ? AND expires_at > ? ORDER BY last_seen_at DESC",
        (user_id, now()),
    ).fetchall()
    return [
        {
            "id": r["id"],
            "device": describe_device(r["user_agent"]),
            "ip": r["ip"],
            "first_seen": r["created_at"],
            "last_seen": r["last_seen_at"],
        }
        for r in rows
    ]


def end_session_by_id(conn: sqlite3.Connection, user_id: str, session_id: str) -> bool:
    """End one of a person's sessions. False when there was no such session."""
    return (
        conn.execute("DELETE FROM sessions WHERE id = ? AND user_id = ?", (session_id, user_id)).rowcount > 0
    )


def device_is_new(conn: sqlite3.Connection, user_id: str, user_agent: str) -> bool:
    """Remember this device for the person; True when they've signed in before, but never from it.
    The first device anyone signs in from isn't "new", and nor is the first after an upgrade from
    a hub that didn't keep track (its sessions are recorded as an unnamed device)."""
    device = describe_device(user_agent)
    known = {r[0] for r in conn.execute("SELECT device FROM known_devices WHERE user_id = ?", (user_id,))}
    if device in known:
        return False
    conn.execute(
        "INSERT INTO known_devices (user_id, device, first_seen) VALUES (?, ?, ?)", (user_id, device, now())
    )
    return bool(known - {""})


def end_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def end_other_sessions(conn: sqlite3.Connection, user_id: str, keep_token: str | None) -> None:
    conn.execute(
        "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
        (user_id, _token_hash(keep_token) if keep_token else ""),
    )


# ---------------------------------------------------------------------------
# Login throttling


class LoginThrottle:
    """At most `limit` failed logins per email address (and per client address)
    within `window`. In memory: one process serves the whole install."""

    def __init__(self, limit: int = 10, window: timedelta = timedelta(minutes=15)) -> None:
        self.limit = limit
        self.window = window.total_seconds()
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, moment: float) -> list[float]:
        recent = [t for t in self._failures.get(key, []) if moment - t < self.window]
        self._failures[key] = recent
        return recent

    def blocked(self, *keys: str) -> bool:
        moment = time.monotonic()
        with self._lock:
            return any(len(self._recent(k, moment)) >= self.limit for k in keys)

    def failed(self, *keys: str) -> None:
        moment = time.monotonic()
        with self._lock:
            for key in keys:
                self._recent(key, moment).append(moment)

    def succeeded(self, email_key: str) -> None:
        with self._lock:
            self._failures.pop(email_key, None)
