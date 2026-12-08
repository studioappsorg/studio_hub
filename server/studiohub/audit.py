"""History: every change made in the hub, who made it and when (design §10.1).

Each entry carries a summary in plain words, written when it happens, so History reads the
same even after the people in it are renamed or removed. Secrets never go in: details whose
keys look like secrets are dropped before they're stored. Entries are kept for a year.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import Request

from .accounts import Session, describe_device
from .db import now
from .deps import client_ip
from .ids import new_id

Kind = Literal[
    "sign-in", "people", "access", "apps", "backups", "settings", "security", "account", "automations"
]
KINDS: tuple[str, ...] = (
    "sign-in", "people", "access", "apps", "backups", "settings", "security", "account", "automations",
)  # fmt: skip
KEEP = timedelta(days=365)
_SECRET_WORDS = ("password", "token", "secret", "credential", "key")


@dataclass(frozen=True, slots=True)
class Actor:
    type: Literal["user", "support", "app", "system", "automation"]
    id: str | None
    name: str

    @classmethod
    def of(cls, session: Session, support_email: str = "") -> Actor:
        kind: Literal["user", "support"] = (
            "support" if support_email and session.email == support_email else "user"
        )
        return cls(kind, session.user_id, session.name or session.email)

    @classmethod
    def someone(cls, user_id: str | None, name: str) -> Actor:
        """A person acting while not (yet) signed in: signing in, choosing a password."""
        return cls("user", user_id, name)


SYSTEM = Actor("system", None, "StudioHub")


def _clean(details: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in details.items() if not any(word in k.lower() for word in _SECRET_WORDS)}


def record(
    conn: sqlite3.Connection,
    *,
    account_id: str | None,
    actor: Actor,
    kind: Kind,
    action: str,
    summary: str,
    target_type: str = "",
    target_id: str = "",
    details: dict[str, Any] | None = None,
    request: Request | None = None,
) -> None:
    """Add one entry. Call inside the transaction that makes the change, so both happen or neither."""
    conn.execute(
        "INSERT INTO audit (id, account_id, at, actor_type, actor_id, actor_name, kind, action, summary,"
        " target_type, target_id, details, ip, user_agent) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            new_id("audit"),
            account_id,
            now(),
            actor.type,
            actor.id,
            actor.name[:200],
            kind,
            action,
            summary[:500],
            target_type,
            target_id or "",
            json.dumps(_clean(details or {}))[:4000],
            client_ip(request)[:64] if request is not None else "",
            (request.headers.get("user-agent", "") if request is not None else "")[:300],
        ),
    )


def actor_for(request: Request, session: Session) -> Actor:
    """The person behind a signed-in request, marked as support when it's Studio Apps support."""
    return Actor.of(session, getattr(request.app.state.settings, "support_email", ""))


def trim(conn: sqlite3.Connection, moment: datetime | None = None) -> int:
    """Remove entries older than a year. Returns how many went."""
    cutoff = ((moment or datetime.now(UTC)) - KEEP).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return conn.execute("DELETE FROM audit WHERE at < ?", (cutoff,)).rowcount


def entries(
    conn: sqlite3.Connection,
    account_id: str,
    *,
    actor: str | None = None,
    kind: str | None = None,
    since: str | None = None,
    until: str | None = None,
    before: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[sqlite3.Row]:
    """Newest first. `before` is the id of the last entry already shown."""
    where, args = _matching(account_id, actor, kind, since, until)
    sql = f"SELECT * FROM audit WHERE {where}"
    if before:
        sql += " AND (at, id) < (SELECT at, id FROM audit WHERE id = ?)"
        args.append(before)
    sql += " ORDER BY at DESC, id DESC LIMIT ? OFFSET ?"
    return conn.execute(sql, [*args, limit, offset]).fetchall()


def count(
    conn: sqlite3.Connection,
    account_id: str,
    *,
    actor: str | None = None,
    kind: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> int:
    where, args = _matching(account_id, actor, kind, since, until)
    return int(conn.execute(f"SELECT COUNT(*) FROM audit WHERE {where}", args).fetchone()[0])


def _matching(
    account_id: str, actor: str | None, kind: str | None, since: str | None, until: str | None
) -> tuple[str, list[Any]]:
    sql = "account_id = ?"
    args: list[Any] = [account_id]
    if actor:
        sql += " AND actor_id = ?"
        args.append(actor)
    if kind:
        sql += " AND kind = ?"
        args.append(kind)
    if since:
        sql += " AND at >= ?"
        args.append(since)
    if until:
        sql += " AND at < ?"
        args.append(until)
    return sql, args


def public(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "at": row["at"],
        "actor": {"type": row["actor_type"], "id": row["actor_id"], "name": row["actor_name"]},
        "kind": row["kind"],
        "action": row["action"],
        "summary": row["summary"],
        "target": {"type": row["target_type"], "id": row["target_id"]},
        "details": json.loads(row["details"] or "{}"),
        "ip": row["ip"],
        "device": _device(row["user_agent"]),
    }


def _device(user_agent: str) -> str:
    return describe_device(user_agent) if user_agent else ""


def note(
    conn: sqlite3.Connection,
    request: Request,
    session: Session,
    kind: Kind,
    action: str,
    summary: str,
    *,
    target_type: str = "",
    target_id: str = "",
    details: dict[str, Any] | None = None,
    in_transaction: bool = False,
) -> None:
    """Record something a signed-in person did. Opens its own transaction unless told one's open."""

    def write() -> None:
        record(
            conn, account_id=session.account_id, actor=actor_for(request, session), kind=kind, action=action,
            summary=summary, target_type=target_type, target_id=target_id, details=details, request=request,
        )  # fmt: skip

    if in_transaction:
        write()
    else:
        from .db import transaction

        with transaction(conn):
            write()
