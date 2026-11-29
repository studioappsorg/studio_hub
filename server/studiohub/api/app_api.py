"""/_hub/api/apps/{app}/…: what Studio apps ask the hub, with their install's credential.

Apps call these at the hub's internal address (never through the gateway), sending
`Authorization: Bearer shc_…`, the credential `studiohub register-app` printed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import Field

from .. import jobs
from ..config import Settings
from ..db import now, transaction
from ..deps import Db
from ..errors import ProblemError
from ..ids import new_id
from ..keys import signing_keys
from ..schemas import Strict

router = APIRouter(prefix="/api/apps/{app}", tags=["For apps"])


def calling_app(app: str, conn: Db, authorization: Annotated[str | None, Header()] = None) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM apps WHERE slug = ?", (app,)).fetchone()
    token = (authorization or "").removeprefix("Bearer ").strip()
    expected = row["credential_hash"] if row is not None else ""
    given = hashlib.sha256(token.encode()).hexdigest()
    if not token or not expected or not hmac.compare_digest(given, expected):
        raise ProblemError(401, "unauthorized", "Unknown app credential", None)
    result: sqlite3.Row = row
    return result


CallingApp = Annotated[sqlite3.Row, Depends(calling_app)]


def _account(conn: sqlite3.Connection, app: sqlite3.Row, username: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT a.* FROM accounts a JOIN account_apps aa ON aa.account_id = a.id"
        " WHERE a.username = ? AND aa.app_id = ?",
        (username, app["id"]),
    ).fetchone()
    if row is None:
        raise ProblemError(404, "not-found", "That account doesn't use this app", None)
    return row


@router.get("/accounts", summary="Accounts that use this app")
def accounts(conn: Db, app: CallingApp) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT a.id, a.username, a.sync_version FROM accounts a JOIN account_apps aa ON aa.account_id = a.id"
        " WHERE aa.app_id = ? AND a.status = 'active' ORDER BY a.username",
        (app["id"],),
    ).fetchall()
    return {"data": [{"id": r["id"], "account": r["username"], "version": r["sync_version"]} for r in rows]}


@router.get("/accounts/{account}/users", summary="Everyone in the account who may open this app")
def users(account: str, conn: Db, app: CallingApp, version: int | None = None) -> dict[str, Any]:
    """With `?version=` the app last saw: `changed: false` and no list when nothing moved."""
    row = _account(conn, app, account)
    current = row["sync_version"]
    if version == current:
        return {"version": current, "changed": False}
    return {"version": current, "changed": True, "users": jobs.account_users(conn, row["id"], app["id"])}


class Event(Strict):
    type: Annotated[str, Field(min_length=1, max_length=60, pattern=r"^[a-z][a-z0-9_.-]*$")]
    account: Annotated[str | None, Field(max_length=60)] = None
    payload: dict[str, Any] = Field(default_factory=dict)


@router.post("/events", status_code=204, summary="Tell the hub something happened")
def event(body: Event, conn: Db, app: CallingApp) -> Response:
    """For example `started` with the app's version, or `migration_failed` for an account."""
    with transaction(conn):
        account_id = _account(conn, app, body.account)["id"] if body.account else None
        conn.execute(
            "INSERT INTO events (id, app_id, account_id, type, payload, received_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (new_id("event"), app["id"], account_id, body.type, json.dumps(body.payload)[:5000], now()),
        )
        if body.type == "started" and isinstance(body.payload.get("version"), str):
            conn.execute(
                "UPDATE apps SET version = ? WHERE id = ?", (body.payload["version"][:40], app["id"])
            )
    return Response(status_code=204)


well_known = APIRouter(include_in_schema=False)


@well_known.get("/.well-known/jwks.json")
def jwks(request: Request) -> dict[str, Any]:
    """The public keys apps check the hub's signed calls with."""
    settings: Settings = request.app.state.settings
    return {"keys": [key.jwk() for key in signing_keys(settings)]}
