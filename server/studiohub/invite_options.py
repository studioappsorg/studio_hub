"""More to choose for an app when inviting someone (an app's manifest says `invite_options`).

Inbox asks for the person's mailbox address and how many domains and addresses they can add.
The Add someone box asks the app for its fields (`fields`) when the app is ticked, and the choices
go to the app's check (`check`) before the invite is saved: a problem stops the invite and shows
beside the field. What the app accepted is kept with the person (`user_app_options`) and sent to
the app with them as "urn:studioapps:options" (jobs.user_document), so it's there when they accept.

    GET  /_studio/accounts/{a}/invite-options?person=&email=  -> {"fields": [{key, label, type, ...}]}
    POST /_studio/accounts/{a}/invite-options/check  {"user_id", "values"} -> {"problems": {key: why}}
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from urllib.parse import quote

from . import apps, jws
from .config import Settings
from .dashboard import Transport, call
from .db import now
from .keys import ensure_signing_key

FIELD_TYPES = {"address", "number", "text"}


class OptionsUnavailable(RuntimeError):
    """The app didn't answer, or answered nonsense."""


def offered(row: sqlite3.Row) -> bool:
    return apps.manifest_of(row).invite_options


def fields(
    settings: Settings, conn: sqlite3.Connection, transport: Transport, app: sqlite3.Row, account: str,
    name: str, email: str,
) -> list[dict[str, Any]]:  # fmt: skip
    query = f"person={quote(name[:200])}&email={quote(email[:320])}"
    path = f"/_studio/accounts/{quote(account)}/invite-options?{query}"
    try:
        reply = call(settings, conn, transport, app, path)
    except Exception as exc:
        raise OptionsUnavailable(str(exc)) from None
    found = reply.get("fields") if isinstance(reply, dict) else None
    if not isinstance(found, list):
        raise OptionsUnavailable("no fields in its answer")
    return [f for f in found[:20] if isinstance(f, dict) and f.get("type") in FIELD_TYPES and f.get("key")]


def check(
    settings: Settings, conn: sqlite3.Connection, transport: Transport, app: sqlite3.Row, account: str,
    user_id: str, values: dict[str, Any],
) -> dict[str, str]:  # fmt: skip
    """The app's problems with the values ({} when it took them and holds what it needs)."""
    key = ensure_signing_key(settings)
    install = conn.execute("SELECT install_id FROM install").fetchone()["install_id"]
    token = jws.sign(key, {"iss": install, "aud": app["slug"], "sub": "studiohub"})
    url = f"{app['upstream'].rstrip('/')}/_studio/accounts/{quote(account)}/invite-options/check"
    body = json.dumps({"user_id": user_id, "values": values}).encode()
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    status, reply = transport("POST", url, headers, body)
    if not 200 <= status < 300:
        raise OptionsUnavailable(f"answered {status or 'nothing'}")
    try:
        problems = json.loads(reply).get("problems") or {}
    except (ValueError, AttributeError):
        raise OptionsUnavailable("answered nonsense") from None
    return {str(k): str(v)[:300] for k, v in problems.items()} if isinstance(problems, dict) else {}


def keep(conn: sqlite3.Connection, user_id: str, app_id: str, values: dict[str, Any]) -> None:
    """Call inside a transaction."""
    conn.execute(
        "INSERT OR REPLACE INTO user_app_options (user_id, app_id, options, created_at) VALUES (?, ?, ?, ?)",
        (user_id, app_id, json.dumps(values), now()),
    )


def of(conn: sqlite3.Connection, user_id: str, app_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT options FROM user_app_options WHERE user_id = ? AND app_id = ?", (user_id, app_id)
    ).fetchone()
    return dict(json.loads(row["options"])) if row else {}
