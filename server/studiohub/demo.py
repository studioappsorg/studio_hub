"""Demo accounts (README "Demo accounts"): the Demo module fills every app with a sample business.

The Demo module is an app like any other, marked `"demo_module": true` in its manifest. It works
out the sample business (people, the hub's settings, and one document per app, every date
already absolute) and hands it to the hub as a **run**. The job runner then, for one account:

1. with an older Demo module that names a sink elsewhere, checks the account's email already
   goes there;
2. on the first load, checks every app with a loader is still empty for the account, and backs the
   account up first (a manual backup, kept until deleted);
3. with the Demo module's own sink, points the account's email at it: the module's container,
   which keeps the mail and delivers nothing. Every run does, so it follows the module when it's
   updated. A run never points email anywhere else;
4. fills the hub's own parts: business settings (never Sending) and the demo people, who get the
   published password and their app access, without invites;
5. calls each app's `POST /_studio/accounts/{account}/demo/load` in order, passing on the IDs
   earlier apps made, so Ledger can point at a Members order;
6. marks the account as a demo account, which puts a notice in the StudioHub bar.

A reset is the same run again: each app empties its own data first (`replace`), which only the app
can do safely while it holds its databases open, and the dates are worked out afresh.
Visitors sign in with everyday roles, so the apps' own rule (critical settings are Owner-only)
keeps them away from email, domains and people; nothing else is locked.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta
from email.utils import formataddr
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import EmailStr, Field, model_validator

from . import accounts, apps, audit, business, jobs
from .config import Settings
from .db import now, transaction
from .ids import new_id
from .schemas import Strict, normalise_email

log = logging.getLogger("studiohub")

LOAD_ORDER = ("contact", "ledger", "members", "bookings", "forms", "mail", "pages", "groups", "inbox")
"""Who's loaded first: people before what they bought, what they bought before their bookings.
Apps not named here come after, in slug order. Campaign's slug is `mail`."""

DEMO_SECTIONS = ("profile", "branding", "regional", "tax", "website", "roles")
"""Business settings a run may fill. Never `sending`: that's how mail stays in the sink."""

STALE = timedelta(hours=1)
"""A run still `running` after this was interrupted (the hub restarted part way)."""

Call = Callable[..., Any]
"""JobRunner._call: (app, method, path, body=None, *, missing_ok=False, slow=False) -> reply.
Loading is `slow`: an app that builds its records through its own API (Ledger) needs a while."""


class DemoError(Exception):
    """The run can't go ahead; the message says why, for the Demo screen."""


# --------------------------------------------------------------------------- what a run asks for


class DemoPerson(Strict):
    key: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_.-]*$", max_length=60)]
    name: Annotated[str, Field(min_length=1, max_length=200)]
    email: EmailStr
    password: Annotated[str, Field(min_length=8, max_length=200)]
    apps: dict[str, Annotated[str, Field(max_length=40)]] = Field(default_factory=dict)
    """App slug: role in that app, or "default" for the app's everyday role. `"*"` means every
    app but Demo itself. Apps the account doesn't use are skipped."""


class OwnSink(Strict):
    """The Demo module's own mail sink, inside its container (Demo 0.2.0 on)."""

    port: Annotated[int, Field(ge=1, le=65535)]
    from_name: Annotated[str, Field(max_length=200)] = ""
    from_email: EmailStr


class DemoRunIn(Strict):
    kind: Literal["load", "reset"] = "load"
    own_sink: OwnSink | None = None
    """Point the account's email at the Demo module's own sink: its container, at this port.
    Every run does, so it follows the module to a new container when it's updated."""
    sink_host: Annotated[str | None, Field(min_length=1, max_length=253)] = None
    """Or a mail sink elsewhere (Demo 0.1.0): the run stops unless the account already sends through
    exactly this server."""
    notice: Annotated[str, Field(max_length=120)] = "Demo"
    """What the StudioHub bar shows on the account, e.g. "Demo · resets daily at 2:00"."""
    people: Annotated[list[DemoPerson], Field(max_length=200)] = Field(default_factory=list)
    settings: dict[str, dict[str, Any]] = Field(default_factory=dict)
    """Business settings sections to fill (`profile`, `regional`…); `sending` is refused."""
    apps: dict[str, dict[str, Any]] = Field(default_factory=dict)
    """App slug: that app's document (`format`, `business`, `records`…), defined in its docs."""

    @model_validator(mode="after")
    def _one_sink(self) -> DemoRunIn:
        if (self.own_sink is None) == (self.sink_host is None):
            raise ValueError("Give own_sink or sink_host")
        return self


# --------------------------------------------------------------------------- reading


def is_demo_module(app: sqlite3.Row) -> bool:
    return bool(getattr(apps.manifest_of(app), "demo_module", False))


def loader_format(app: sqlite3.Row) -> int | None:
    """The demo format an app loads, from its manifest; None when it has no loader."""
    declared = apps.manifest_of(app).demo
    return declared.format if declared is not None else None


def loaders(conn: sqlite3.Connection, account_id: str) -> list[sqlite3.Row]:
    """The account's apps with a demo loader, in load order."""
    rows = [r for r in apps.account_apps(conn, account_id) if loader_format(r) is not None]
    rank = {slug: n for n, slug in enumerate(LOAD_ORDER)}
    return sorted(rows, key=lambda r: (rank.get(r["slug"], len(rank)), r["slug"]))


def sending_host(conn: sqlite3.Connection, account_id: str) -> tuple[str, str]:
    """How the account's email leaves: (method, mail server host). Host is "" unless SMTP."""
    sending = business.section(conn, account_id, "sending")
    host = sending.smtp.host if sending.method == "smtp" else ""
    return sending.method, (host or "").strip().lower()


def _run_view(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "status": row["status"],
        "error": row["error"],
        "result": json.loads(row["result"] or "{}"),
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


def status(conn: sqlite3.Connection, account: sqlite3.Row) -> dict[str, Any]:
    """What the Demo screen shows: is this a demo, where mail goes, which apps can be filled."""
    method, host = sending_host(conn, account["id"])
    runs = conn.execute(
        "SELECT * FROM demo_runs WHERE account_id = ? ORDER BY created_at DESC LIMIT 5", (account["id"],)
    ).fetchall()
    return {
        "demo": bool(account["demo_notice"]),
        "notice": account["demo_notice"],
        "demo_at": account["demo_at"],
        "sending": {"method": method, "host": host},
        "apps": [
            {"slug": r["slug"], "name": r["name"], "format": loader_format(r)}
            for r in apps.account_apps(conn, account["id"])
            if not is_demo_module(r)
        ],
        "runs": [_run_view(r) for r in runs],
    }


def get_run(conn: sqlite3.Connection, account_id: str, run_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM demo_runs WHERE id = ? AND account_id = ?", (run_id, account_id)
    ).fetchone()
    return _run_view(row) if row is not None else None


# --------------------------------------------------------------------------- asking


def queue_run(conn: sqlite3.Connection, account_id: str, app_id: str, body: DemoRunIn) -> str:
    """Add a run for the job runner. One at a time per account. Call inside a transaction."""
    if "sending" in body.settings:
        raise DemoError("A demo never changes how email is sent")
    unknown = sorted(set(body.settings) - set(DEMO_SECTIONS))
    if unknown:
        raise DemoError(f"No settings section called {unknown[0]}")
    busy = conn.execute(
        "SELECT 1 FROM demo_runs WHERE account_id = ? AND status IN ('queued', 'running')", (account_id,)
    ).fetchone()
    if busy:
        raise DemoError("The sample business is already being loaded")
    run_id = new_id("demo")
    conn.execute(
        "INSERT INTO demo_runs (id, account_id, app_id, kind, request, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (run_id, account_id, app_id, body.kind, body.model_dump_json(), now()),
    )
    return run_id


def end(conn: sqlite3.Connection, account_id: str) -> None:
    """Stop treating the account as a demo: the notice goes. Its data and people stay. In a transaction."""
    conn.execute("UPDATE accounts SET demo_notice = '', demo_at = NULL WHERE id = ?", (account_id,))


# --------------------------------------------------------------------------- running


def next_run(conn: sqlite3.Connection, at: datetime) -> sqlite3.Row | None:
    """The oldest queued run, after failing any left `running` by a restart."""
    cutoff = (at - STALE).isoformat().replace("+00:00", "Z")
    with transaction(conn):
        conn.execute(
            "UPDATE demo_runs SET status = 'failed', error = 'Interrupted: StudioHub restarted part way',"
            " request = '{}', finished_at = ? WHERE status = 'running' AND started_at < ?",
            (now(), cutoff),
        )
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM demo_runs WHERE status = 'queued' ORDER BY created_at LIMIT 1"
    ).fetchone()
    return row


def run(settings: Settings, conn: sqlite3.Connection, row: sqlite3.Row, call: Call) -> None:
    """Carry out one run and record how it went. Never raises."""
    with transaction(conn):
        conn.execute(
            "UPDATE demo_runs SET status = 'running', started_at = ? WHERE id = ?", (now(), row["id"])
        )
    result: dict[str, Any] = {"apps": {}, "warnings": []}
    try:
        body = DemoRunIn.model_validate_json(row["request"])
        account = conn.execute("SELECT * FROM accounts WHERE id = ?", (row["account_id"],)).fetchone()
        if account is None:
            raise DemoError("The account has gone")
        module = conn.execute("SELECT * FROM apps WHERE id = ?", (row["app_id"],)).fetchone()
        if module is None:
            raise DemoError("The Demo module has gone")
        _load(settings, conn, account, module, body, call, result)
    except DemoError as exc:
        _finish(conn, row["id"], "failed", result, str(exc))
        return
    except Exception as exc:  # anything unexpected: the screen says so, the log has the detail
        log.exception("Demo run %s failed", row["id"])
        _finish(conn, row["id"], "failed", result, f"Something went wrong: {exc}"[:500])
        return
    failed = [slug for slug, r in result["apps"].items() if r["status"] == "failed"]
    _finish(conn, row["id"], "partial" if failed else "done", result, "")


def _finish(conn: sqlite3.Connection, run_id: str, state: str, result: dict[str, Any], error: str) -> None:
    with transaction(conn):
        conn.execute(
            "UPDATE demo_runs SET status = ?, result = ?, error = ?, request = '{}', finished_at = ?"
            " WHERE id = ?",
            (state, json.dumps(result)[:200_000], error, now(), run_id),
        )


def _load(
    settings: Settings,
    conn: sqlite3.Connection,
    account: sqlite3.Row,
    module: sqlite3.Row,
    body: DemoRunIn,
    call: Call,
    result: dict[str, Any],
) -> None:
    account_id, username = account["id"], account["username"]
    method, host = sending_host(conn, account_id)
    if body.sink_host is not None and (method != "smtp" or host != body.sink_host.strip().lower()):
        where = f"the mail server {host}" if host else "no mail sink"
        raise DemoError(
            f"Email for this account goes to {where}, not the mail sink {body.sink_host}. In Settings >"
            " Email, choose Mail server and enter the sink's details, then try again."
        )
    fill = loaders(conn, account_id)
    replace = bool(account["demo_notice"])  # already a demo: apps empty themselves first
    base = f"/_studio/accounts/{username}/demo"

    if not replace:
        busy = []
        for app in fill:
            reply = call(app, "GET", base, missing_ok=True)
            if reply is not None and not reply.get("empty", False):
                busy.append(app["name"])
        if busy:
            raise DemoError(
                f"{', '.join(busy)} already {'has' if len(busy) == 1 else 'have'} data in this account."
                " The sample business only goes into a new account, so nothing real is replaced."
            )
        from . import backups

        result["backup"] = backups.backup(settings, conn, account, "manual")["id"]

    if body.own_sink is not None:
        result["sink"] = _use_own_sink(conn, account_id, module, body.own_sink)
    people = _hub_parts(conn, account_id, body, result)

    refs: dict[str, str] = {}
    business_doc = _business(conn, account_id)
    for app in fill:
        slug = app["slug"]
        doc = body.apps.get(slug)
        if doc is None:
            result["apps"][slug] = {"status": "skipped", "reason": "No sample data for this app"}
            continue
        wanted, have = doc.get("format"), loader_format(app)
        if wanted != have:
            result["apps"][slug] = {
                "status": "skipped",
                "reason": f"The Demo module has format {wanted} and {app['name']} loads format {have};"
                " update the older one",
            }
            continue
        payload = {
            **doc,
            "business": {**business_doc, **(doc.get("business") or {})},
            "people": people,
            "refs": dict(refs),
            "replace": replace,
        }
        try:
            reply = call(app, "POST", f"{base}/load", payload, slow=True) or {}
        except Exception as exc:
            result["apps"][slug] = {"status": "failed", "reason": str(exc)[:500]}
            continue
        ids = reply.get("ids") or {}
        for key, value in ids.items():
            refs[f"{slug}.{key}"] = str(value)
        result["apps"][slug] = {
            "status": "loaded",
            "counts": reply.get("counts") or {},
            "warnings": [str(w)[:300] for w in (reply.get("warnings") or [])][:50],
        }
    for slug in sorted(set(body.apps) - {a["slug"] for a in fill}):
        result["apps"][slug] = {
            "status": "skipped",
            "reason": "Not installed here, or has no demo loader yet",
        }

    with transaction(conn):
        conn.execute(
            "UPDATE accounts SET demo_notice = ?, demo_at = ? WHERE id = ?",
            (body.notice or "Demo", now(), account_id),
        )
        audit.record(
            conn,
            account_id=account_id,
            actor=audit.SYSTEM,
            kind="account",
            action="demo.loaded" if not replace else "demo.reset",
            summary="Loaded the sample business" if not replace else "Reset the sample business",
            details={"apps": {s: r["status"] for s, r in result["apps"].items()}},
        )


def _business(conn: sqlite3.Connection, account_id: str) -> dict[str, Any]:
    """What every app's loader is told about the business, from the hub's settings."""
    profile = business.section(conn, account_id, "profile")
    regional = business.section(conn, account_id, "regional")
    out = {
        "name": getattr(profile, "trading_name", "") or getattr(profile, "business_name", ""),
        "time_zone": getattr(regional, "time_zone", ""),
        "currency": getattr(regional, "currency", ""),
    }
    return {k: v for k, v in out.items() if v}


def _grants(installed: dict[str, sqlite3.Row], wanted: dict[str, str]) -> list[tuple[sqlite3.Row, str]]:
    """What a demo person may open: `{"*": "default"}` is every app but Demo itself, each with its
    everyday (default) role; a named app overrides it. Apps the account doesn't use are skipped."""
    chosen: dict[str, str] = {}
    if "*" in wanted:
        chosen = {slug: wanted["*"] for slug, app in installed.items() if not is_demo_module(app)}
    chosen.update({slug: role for slug, role in wanted.items() if slug != "*"})
    out = []
    for slug, role in chosen.items():
        app = installed.get(slug)
        if app is not None:
            out.append((app, apps.manifest_of(app).default_role if role == "default" else role))
    return out


def _use_own_sink(conn: sqlite3.Connection, account_id: str, module: sqlite3.Row, sink: OwnSink) -> str:
    """Every app's email, and the account's, to the Demo module's own sink: the module's container
    on the apps' network, which keeps what it's sent and delivers nothing. Returns the server."""
    host = urlsplit(str(module["upstream"] or "")).hostname or ""
    if not host:
        raise DemoError("The Demo module isn't running, so there's no mail sink to send to")
    smtp = {"host": host, "port": sink.port, "security": "none", "username": "", "password": ""}
    with transaction(conn):
        sender = formataddr((sink.from_name, str(sink.from_email)))
        business.use_mail_server(conn, account_id, smtp, sender, None, None)
    return f"{host}:{sink.port}"


def _hub_parts(
    conn: sqlite3.Connection, account_id: str, body: DemoRunIn, result: dict[str, Any]
) -> dict[str, str]:
    """Business settings and the demo people. Returns {person key: user id}."""
    warnings: list[str] = result["warnings"]
    people: dict[str, str] = {}
    with transaction(conn):
        for name, value in body.settings.items():
            try:
                business.save(conn, account_id, name, value, None)
            except business.SettingsError as exc:
                warnings.append(f"Settings > {name}: {exc}")
        installed = {r["slug"]: r for r in apps.account_apps(conn, account_id)}
        keep: set[str] = set()
        for person in body.people:
            email = normalise_email(str(person.email))
            existing = conn.execute(
                "SELECT id, demo FROM users WHERE account_id = ? AND email = ?", (account_id, email)
            ).fetchone()
            if existing is not None and not existing["demo"]:
                warnings.append(f"{email} is a real person here, so the demo left them alone")
                continue
            if existing is None:
                user_id = accounts.create_user(
                    conn, account_id=account_id, email=email, name=person.name, role="user",
                    password=person.password,
                )  # fmt: skip
                conn.execute("UPDATE users SET demo = 1 WHERE id = ?", (user_id,))
            else:
                user_id = existing["id"]
                conn.execute(
                    "UPDATE users SET name = ?, password_hash = ?, status = 'active' WHERE id = ?",
                    (person.name, accounts.hash_password(person.password), user_id),
                )
            keep.add(user_id)
            people[person.key] = user_id
            for app, role in _grants(installed, person.apps):
                try:
                    apps.set_grant(conn, user_id, app, role)
                except ValueError as exc:
                    warnings.append(f"{person.name}: {exc}")
            jobs.user_changed(conn, user_id, account_id)
        # Demo people the sample business no longer has (an older scenario) go.
        for row in conn.execute(
            "SELECT id FROM users WHERE account_id = ? AND demo = 1", (account_id,)
        ).fetchall():
            if row["id"] not in keep:
                had = [
                    r["app_id"]
                    for r in conn.execute("SELECT app_id FROM grants WHERE user_id = ?", (row["id"],))
                ]
                conn.execute("DELETE FROM users WHERE id = ?", (row["id"],))
                jobs.user_changed(conn, row["id"], account_id, had)
    return people
