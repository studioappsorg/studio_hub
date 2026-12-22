"""/_hub/api/apps/{app}/…: what Studio apps ask the hub, with their install's credential.

Apps call these at the hub's internal address (never through the gateway), sending
`Authorization: Bearer shc_…`, the credential `studiohub register-app` printed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Header, Request, Response
from pydantic import Field

from .. import apps, jobs
from ..config import Settings
from ..db import now, transaction
from ..deps import Db
from ..errors import ProblemError
from ..ids import new_id
from ..keys import signing_keys
from ..schemas import Strict

router = APIRouter(prefix="/api/apps/{app}", tags=["For apps"])
log = logging.getLogger("studiohub")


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


@router.get("/accounts/{account}/settings", summary="The account's shared business settings")
def settings(account: str, conn: Db, app: CallingApp, version: int | None = None) -> dict[str, Any]:
    """Apps pull on start-up and hourly with the last `version` they saw (design §5.2): `changed:
    false` and nothing else when it hasn't moved. Only the sections the app declared."""
    from .. import business

    row = _account(conn, app, account)
    current = business.version(conn, row["id"])
    if version == current:
        return {"version": current, "changed": False}
    return {"changed": True, **business.document(conn, row["id"], app)}


class MailFile(Strict):
    filename: Annotated[str, Field(min_length=1, max_length=200)]
    content_type: Annotated[str, Field(max_length=100, pattern=r"^[a-z0-9.+-]+/[a-z0-9.+-]+$")] = (
        "application/octet-stream"
    )
    content: Annotated[str, Field(max_length=14_000_000)]
    """Base64."""


class MailPicture(Strict):
    cid: Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._@-]+$")]
    content_type: Annotated[str, Field(max_length=100, pattern=r"^image/[a-z0-9.+-]+$")] = "image/png"
    content: Annotated[str, Field(max_length=3_000_000)]
    """Base64."""


class Mail(Strict):
    """A `studioapps.mail.Message`."""

    to: Annotated[str, Field(min_length=3, max_length=320)]
    subject: Annotated[str, Field(min_length=1, max_length=300)]
    text: Annotated[str, Field(min_length=1, max_length=200_000)]
    html: Annotated[str | None, Field(max_length=500_000)] = None
    from_name: Annotated[str, Field(max_length=200)] = ""
    from_email: Annotated[str, Field(max_length=320)] = ""
    reply_to: Annotated[str, Field(max_length=320)] = ""
    headers: dict[str, Annotated[str, Field(max_length=1000)]] = Field(default_factory=dict)
    template: Annotated[str, Field(max_length=100)] = ""
    data: dict[str, Any] = Field(default_factory=dict)
    attachments: Annotated[list[MailFile], Field(max_length=10)] = Field(default_factory=list)
    inline: Annotated[list[MailPicture], Field(max_length=4)] = Field(default_factory=list)
    """Pictures the HTML shows as cid:… (a logo), carried in the email."""
    designed: bool = False
    """The HTML is a whole email in the business's look already: sent as it is."""


@router.post("/accounts/{account}/mail", status_code=202, summary="Send an email for the account")
def mail(account: str, body: Mail, conn: Db, app: CallingApp) -> dict[str, Any]:
    """Sent with the account's settings, through Campaign's Notifications when the account uses
    Campaign (design §5.3). Queued and retried; the id is for the app's own records."""
    from studioapps.mail import MailError, Message

    from .. import appmail

    row = _account(conn, app, account)
    if len(body.headers) > 20:
        raise ProblemError(422, "headers", "Too many headers", None)
    try:
        with transaction(conn):
            mail_id = appmail.queue(conn, row["id"], app["id"], Message.from_json(body.model_dump()))
    except MailError as exc:
        raise ProblemError(422, "bad-message", str(exc), None) from exc
    return {"id": mail_id, "status": "waiting"}


class Event(Strict):
    """Contract 1 sends `type`, `account` and `payload`. Contract 2 (StudioHub-Functional-Design.md
    §4.3) sends `id`, `type`, `account`, `occurred_at`, `actor`, `data` and `caused_by`; the hub
    ignores an `id` it already has, so apps can safely send again after a timeout."""

    type: Annotated[str, Field(min_length=1, max_length=60, pattern=r"^[a-z][a-z0-9_.-]*$")]
    account: Annotated[str | None, Field(max_length=60)] = None
    payload: dict[str, Any] = Field(default_factory=dict)
    id: Annotated[str | None, Field(min_length=1, max_length=100)] = None
    occurred_at: Annotated[str | None, Field(max_length=40)] = None
    actor: dict[str, Any] | None = None
    data: dict[str, Any] | None = None
    caused_by: Annotated[str | None, Field(max_length=100)] = None
    link: Annotated[str | None, Field(max_length=300)] = None
    """Where the record is, inside the app ("/ledger/invoices/inv_1"), for the activity feed."""


_PLACEHOLDER = re.compile(r"\{([a-zA-Z0-9_.]+)\}")


def feed_text(template: str, data: dict[str, Any]) -> str:
    """Fill `{customer.name}`-style placeholders from the event's data; unknown ones stay blank."""

    def value(match: re.Match[str]) -> str:
        current: Any = data
        for part in match.group(1).split("."):
            current = current.get(part) if isinstance(current, dict) else None
        return "" if current is None or isinstance(current, dict | list) else str(current)

    return _PLACEHOLDER.sub(value, template)[:300]


@router.post("/events", status_code=204, summary="Tell the hub something happened")
def event(body: Event, conn: Db, app: CallingApp) -> Response:
    """For example `started` with the app's version, or `migration_failed` for an account."""
    data = body.data if body.data is not None else body.payload
    declared = next((e for e in apps.manifest_of(app).events if e.type == body.type), None)
    text = feed_text(declared.summary, data) if declared is not None and declared.feed else ""
    stored = {**data, **({"actor": body.actor} if body.actor else {})}
    with transaction(conn):
        account_id = _account(conn, app, body.account)["id"] if body.account else None
        if (
            body.id is not None
            and conn.execute(
                "SELECT 1 FROM events WHERE app_id = ? AND app_event_id = ?", (app["id"], body.id)
            ).fetchone()
        ):
            return Response(status_code=204)  # already have it
        event_id = new_id("event")
        conn.execute(
            "INSERT INTO events (id, app_id, account_id, type, payload, received_at, app_event_id,"
            " occurred_at, caused_by, feed_text, link) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event_id,
                app["id"],
                account_id,
                body.type,
                json.dumps(stored)[:5000],
                now(),
                body.id,
                body.occurred_at,
                body.caused_by,
                text,
                body.link or "",
            ),
        )
        if account_id is not None:
            # Automations this sets off start in the same transaction: an event is never lost
            # between being stored and being acted on (design §6.2).
            from .. import automations

            # A fault in matching mustn't stop events arriving: undo just this part and carry on.
            conn.execute("SAVEPOINT automations")
            try:
                automations.on_event(
                    conn, account_id, app,
                    {
                        "id": body.id or event_id, "type": body.type, "app": app["slug"],
                        "occurred_at": body.occurred_at or now(), "actor": body.actor, "data": data,
                        "link": body.link,
                    },
                    event_id=event_id, caused_by=body.caused_by,
                )  # fmt: skip
            except Exception:
                log.exception("Couldn't start automations for %s event %s", app["slug"], body.type)
                conn.execute("ROLLBACK TO automations")
            conn.execute("RELEASE automations")
        if body.type == "started" and isinstance(data.get("version"), str):
            conn.execute("UPDATE apps SET version = ? WHERE id = ?", (data["version"][:40], app["id"]))
    return Response(status_code=204)


# --------------------------------------------------------------------------- asking another app

ASK_LIMIT = 64 * 1024
"""The most a question may carry."""


@router.post(
    "/accounts/{account}/ask/{target}/{name}",
    summary="Ask another app something straight away (an answer it declares for this app)",
)
def ask(
    account: str,
    target: str,
    name: str,
    question: Annotated[dict[str, Any], Body()],
    request: Request,
    conn: Db,
    app: CallingApp,
) -> Response:
    """Bookings asking Members to hold a class from someone's pack, say. The hub checks that the
    account uses both apps and that the other app answers this question for this one, then asks
    it, signed as the hub (with `from`: the asking app), at `POST /_studio/accounts/{a}/answers/
    {name}`, and passes its answer back. Its 2xx, 404, 409 and 422 answers come back as they are;
    anything else, or no answer, is a 502."""
    from .. import jws
    from ..keys import ensure_signing_key

    body = json.dumps(question).encode()
    if len(body) > ASK_LIMIT:
        raise ProblemError(413, "too-large", "The question is too large", None)
    _account(conn, app, account)
    other = conn.execute("SELECT * FROM apps WHERE slug = ?", (target,)).fetchone()
    if other is None or not other["upstream"]:
        raise ProblemError(404, "not-found", f"There's no {target} app here", None)
    other_account = _account(conn, other, account)
    declared = next((a for a in apps.manifest_of(other).answers if a.name == name), None)
    if declared is None or app["slug"] not in declared.callers:
        raise ProblemError(
            403, "not-allowed", f"{other['name']} doesn't answer {name} for {app['name']}", None
        )
    settings: Settings = request.app.state.settings
    install = conn.execute("SELECT install_id FROM install").fetchone()["install_id"]
    token = jws.sign(ensure_signing_key(settings), {"iss": install, "aud": other["slug"], "sub": "studiohub",
                                                    "from": app["slug"]})  # fmt: skip
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    url = f"{other['upstream'].rstrip('/')}/_studio/accounts/{other_account['username']}/answers/{name}"
    try:
        status, reply = jobs.http("POST", url, headers, body)
    except OSError as exc:
        raise ProblemError(502, "app-unreachable", f"{other['name']} didn't answer", str(exc)[:200]) from exc
    if not (200 <= status < 300 or status in (404, 409, 422)):
        raise ProblemError(502, "app-failed", f"{other['name']} couldn't answer", f"It said {status}")
    return Response(reply, status_code=status, media_type="application/json")


# --------------------------------------------------------------------------- people


class PersonIn(Strict):
    name: Annotated[str, Field(max_length=200)] = ""
    email: Annotated[str, Field(min_length=3, max_length=254)]
    role: Annotated[str, Field(min_length=1, max_length=60)]
    """One of the app's own roles, except owner."""
    by: Annotated[str, Field(min_length=1, max_length=60)]
    """The hub id of the person in the app who asked (for the invite's wording and the history)."""


def _asker(conn: sqlite3.Connection, account: sqlite3.Row, app: sqlite3.Row, by: str) -> sqlite3.Row:
    """Who asked: someone in the account who can open the app, or looks after the account."""
    row: sqlite3.Row | None = conn.execute(
        "SELECT u.*, r.role AS account_role FROM users u JOIN account_roles r ON r.user_id = u.id"
        " WHERE u.id = ? AND u.account_id = ? AND u.status = 'active'",
        (by, account["id"]),
    ).fetchone()
    if row is None:
        raise ProblemError(403, "unknown-asker", "Only someone in the account can add people", None)
    if row["account_role"] not in ("owner", "admin") and app["slug"] not in apps.grants_for_user(conn, by):
        raise ProblemError(
            403, "unknown-asker", f"Only someone who uses {app['name']} can add people to it", None
        )
    return row


def _app_actor(app: sqlite3.Row, asker: sqlite3.Row) -> Any:
    from ..audit import Actor

    return Actor("app", app["id"], f"{app['name']}, for {asker['name'] or asker['email']}")


@router.put("/accounts/{account}/people", summary="People: let someone open this app")
def add_person(account: str, body: PersonIn, request: Request, conn: Db, app: CallingApp) -> dict[str, Any]:
    """For an app that adds its own staff, like Bookings' instructors: someone new to the account
    is invited (an email with a link to choose a password) with this app only; someone already
    here is given this app. Only the app's own roles, never owner; and never the account's
    owner or admins, who look after their own access. `invited`: a new person was invited."""
    from .. import accounts as hub_accounts
    from .. import audit
    from ..schemas import normalise_email
    from .users import send_invite

    row = _account(conn, app, account)
    asker = _asker(conn, row, app, body.by)
    roles = apps.manifest_of(app).role_ids()
    if body.role not in roles or body.role == "owner":
        raise ProblemError(422, "unknown-role", f"{app['name']} can't give that role this way", body.role)
    email = normalise_email(body.email)
    actor = _app_actor(app, asker)
    with transaction(conn):
        person = conn.execute(
            "SELECT u.*, r.role AS account_role FROM users u JOIN account_roles r ON r.user_id = u.id"
            " WHERE u.account_id = ? AND u.email = ?",
            (row["id"], email),
        ).fetchone()
        invited = person is None
        if person is None:
            user_id = hub_accounts.create_user(
                conn, account_id=row["id"], email=email, name=body.name.strip(), role="user", password=None
            )
            apps.set_grant(conn, user_id, app, body.role)
            audit.record(
                conn, account_id=row["id"], actor=actor, kind="people", action="user.invited",
                summary=f"Invited {email} to {app['name']}", target_type="user", target_id=user_id,
                details={"role": "user", "apps": {app["slug"]: body.role}}, request=request,
            )  # fmt: skip
        else:
            user_id = person["id"]
            had = apps.grants_for_user(conn, user_id).get(app["slug"])
            if person["account_role"] not in ("owner", "admin") and had is None:
                apps.set_grant(conn, user_id, app, body.role)
                audit.record(
                    conn, account_id=row["id"], actor=actor, kind="access", action="access.granted",
                    summary=f"{person['name'] or email} can open {app['name']}", target_type="user",
                    target_id=user_id, details={"app": app["slug"], "role": body.role}, request=request,
                )  # fmt: skip
        jobs.user_changed(conn, user_id, row["id"], [app["id"]])
    user = hub_accounts.get_user(conn, user_id)
    assert user is not None
    problem = send_invite(request, conn, user, asker["name"] or asker["email"]) if invited else None
    return {"user_id": user_id, "status": user["status"], "invited": invited, "email_problem": problem}


@router.delete("/accounts/{account}/people/{user_id}", status_code=204, summary="People: take this app away")
def remove_person(
    account: str, user_id: str, by: str, request: Request, conn: Db, app: CallingApp
) -> Response:
    """Only this app: they keep the account and any other apps. Not for the account's owner or
    admins (409). Nothing to take away is fine."""
    from .. import audit

    row = _account(conn, app, account)
    asker = _asker(conn, row, app, by)
    with transaction(conn):
        person = conn.execute(
            "SELECT u.*, r.role AS account_role FROM users u JOIN account_roles r ON r.user_id = u.id"
            " WHERE u.id = ? AND u.account_id = ?",
            (user_id, row["id"]),
        ).fetchone()
        if person is None:
            return Response(status_code=204)
        if person["account_role"] in ("owner", "admin"):
            raise ProblemError(409, "looks-after-account", "They look after the account",
                               "Change their access in StudioHub, under People.")  # fmt: skip
        if app["slug"] in apps.grants_for_user(conn, user_id):
            apps.remove_grant(conn, user_id, app["id"])
            jobs.user_changed(conn, user_id, row["id"], [app["id"]])
            audit.record(
                conn, account_id=row["id"], actor=_app_actor(app, asker), kind="access",
                action="access.removed",
                summary=f"{person['name'] or person['email']} can no longer open {app['name']}",
                target_type="user", target_id=user_id, details={"app": app["slug"]}, request=request,
            )  # fmt: skip
    return Response(status_code=204)


# --------------------------------------------------------------------------- app addresses


def _address_tools(request: Request) -> dict[str, Any]:
    """How the hub checks DNS, rewrites the shared Caddy and checks https (tests swap them)."""
    from .. import addresses
    from ..docker import EngineDocker
    from ..domain import resolve
    from ..runner import http_get, site_writer

    state = request.app.state
    settings: Settings = state.settings
    write = getattr(state, "site_writer", None)
    if write is None and settings.edge_sites_dir:
        write = site_writer(settings, EngineDocker(settings.docker_socket))
    return {
        "resolver": getattr(state, "resolver", resolve),
        "write": addresses.writer(settings, write),
        "get": getattr(state, "http_get", http_get),
    }


class AddressHost(Strict):
    host: Annotated[str, Field(min_length=4, max_length=253)]


@router.get("/accounts/{account}/addresses", summary="App addresses: the account's names for this app")
def list_addresses(account: str, request: Request, conn: Db, app: CallingApp) -> dict[str, Any]:
    """Each address the app declared that the account has given a name, with how far it's got:
    `waiting` (for DNS: `record` says what to add), `certificate`, `live` or `problem` (`detail`)."""
    from .. import addresses

    row = _account(conn, app, account)
    return {"addresses": addresses.of_app(conn, request.app.state.settings, app["id"], row["id"])}


@router.put("/accounts/{account}/addresses/{name}", summary="App addresses: give one a host name")
def put_address(
    account: str, name: str, body: AddressHost, request: Request, conn: Db, app: CallingApp
) -> dict[str, Any]:
    """The business's own name (members.swanriveryoga.com) for the app's declared address `name`.
    The hub checks the DNS now and every five minutes until it points here, then serves it and
    gets its certificate. 409 when the name is the hub's own, kept for email, or already used."""
    from .. import addresses

    row = _account(conn, app, account)
    settings: Settings = request.app.state.settings
    return addresses.put(settings, conn, app, row, name, body.host, **_address_tools(request))


@router.post("/accounts/{account}/addresses/{name}/check", summary="App addresses: check one again now")
def check_address(account: str, name: str, request: Request, conn: Db, app: CallingApp) -> dict[str, Any]:
    from .. import addresses

    row = _account(conn, app, account)
    found = conn.execute(
        "SELECT * FROM app_addresses WHERE app_id = ? AND account_id = ? AND name = ?",
        (app["id"], row["id"], name),
    ).fetchone()
    if found is None:
        raise ProblemError(404, "not-found", "That address has no name yet", None)
    settings: Settings = request.app.state.settings
    return addresses.view(addresses.check(settings, conn, found, **_address_tools(request)), settings)


@router.delete(
    "/accounts/{account}/addresses/{name}", status_code=204, summary="App addresses: take one away"
)
def delete_address(account: str, name: str, request: Request, conn: Db, app: CallingApp) -> Response:
    from .. import addresses

    row = _account(conn, app, account)
    addresses.remove(conn, app, row, name, write=_address_tools(request)["write"])
    return Response(status_code=204)


# --------------------------------------------------------------------------- the Demo module


def _demo_account(conn: sqlite3.Connection, app: sqlite3.Row, account: str) -> sqlite3.Row:
    from .. import demo

    if not demo.is_demo_module(app):
        raise ProblemError(403, "forbidden", "Only the Demo module can load the sample business", None)
    return _account(conn, app, account)


@router.get("/accounts/{account}/demo", summary="Demo: is this a demo account, and what can be filled")
def demo_status(account: str, conn: Db, app: CallingApp) -> dict[str, Any]:
    """Where the account's email goes, which apps have a loader, and the last few runs."""
    from .. import demo

    return demo.status(conn, _demo_account(conn, app, account))


@router.post(
    "/accounts/{account}/demo/runs", status_code=202, summary="Demo: load or reset the sample business"
)
def demo_start(account: str, body: dict[str, Any], conn: Db, app: CallingApp) -> dict[str, Any]:
    """Queued for the job runner; poll the run for how it went. One at a time per account."""
    from pydantic import ValidationError

    from .. import demo

    row = _demo_account(conn, app, account)
    try:
        wanted = demo.DemoRunIn.model_validate(body)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first.get("loc", ()))
        raise ProblemError(
            422, "bad-demo", "The sample business isn't valid", f"{where}: {first['msg']}"
        ) from exc
    try:
        with transaction(conn):
            run_id = demo.queue_run(conn, row["id"], app["id"], wanted)
    except demo.DemoError as exc:
        raise ProblemError(409, "demo-refused", str(exc), None) from exc
    return {"id": run_id, "status": "queued"}


@router.get("/accounts/{account}/demo/runs/{run_id}", summary="Demo: how a run went")
def demo_run(account: str, run_id: str, conn: Db, app: CallingApp) -> dict[str, Any]:
    from .. import demo

    row = _demo_account(conn, app, account)
    found = demo.get_run(conn, row["id"], run_id)
    if found is None:
        raise ProblemError(404, "not-found", "No such run", None)
    return found


@router.delete("/accounts/{account}/demo", status_code=204, summary="Demo: stop being a demo account")
def demo_end(account: str, conn: Db, app: CallingApp) -> Response:
    """The bar's notice goes; the sample data and demo people stay until the owner removes them."""
    from .. import demo

    row = _demo_account(conn, app, account)
    with transaction(conn):
        demo.end(conn, row["id"])
    return Response(status_code=204)


well_known = APIRouter(include_in_schema=False)


@well_known.get("/.well-known/jwks.json")
def jwks(request: Request) -> dict[str, Any]:
    """The public keys apps check the hub's signed calls with."""
    settings: Settings = request.app.state.settings
    return {"keys": [key.jwk() for key in signing_keys(settings)]}
