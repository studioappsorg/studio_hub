"""Cross-app automations (design §6): when something happens in one app, run steps in others.

    Trigger (an app's event, with conditions)  →  step 1  →  step 2  →  …

**Saving.** Each step is an action an app declares in its manifest, or one of the hub's own
(`email.send`, `webhook.post`, `wait`, `notify`). Inputs are fixed values or placeholders
(placeholders.py). When saved, the inputs are checked against the action's JSON Schema, and the
person saving must hold a role in the trigger's app and in every step's app that allows the
action. They become the automation's author; the same check runs again before every step.

**Running.** An event arrives (api/app_api.py) and, in the same transaction, each enabled
automation for it whose conditions hold gets a run. The job runner then runs due steps one at
a time, each called with `Idempotency-Key: <run>:<step>`, retrying with the jobs' back-off
(jobs.BACKOFF). A step that still fails, or fails in a way retrying can't fix, stops the run:
it shows in Needs attention, and the owner can retry from that step or skip it.

Apps are told which run is calling (the signed `run` claim, and the idempotency key's first
part) and send it back as `caused_by` on any event the action leads to. That's how loops stop.

**Guards** (§6.6):
- loops: an event caused by a run of an automation doesn't start that automation again, and
  a chain of automations setting each other off stops at the 3rd;
- at most 500 runs start an hour per account; the rest wait their turn, and the owner is told;
- each automation, or all of an account's, can be paused. A paused automation ignores new
  events, and runs already going wait at their next step until it's switched back on.
"""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import Field

from . import apps, jws, placeholders, schemacheck, webhooks
from .config import Settings
from .db import now, transaction
from .ids import new_id
from .jobs import BACKOFF
from .keys import ensure_signing_key
from .schemas import Strict

log = logging.getLogger("studiohub")

HUB = "hub"
MAX_STEPS = 20
MAX_DEPTH = 3
RUNS_PER_HOUR = 500
KEEP = timedelta(days=90)
NOTICES_KEEP = timedelta(days=30)
WAIT_LIMIT = timedelta(days=30)
PAUSED_RECHECK = timedelta(minutes=1)
STORE_LIMIT = 20_000
"""Characters of a step's input or output kept for the run history."""

Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]

# ------------------------------------------------------------------------------ built-in actions

BUILT_INS: dict[str, dict[str, Any]] = {
    "email.send": {
        "name": "Send an email",
        "summary": "Sent with the account's email settings, through Campaign's Notifications when"
        " Campaign is installed.",
        "input": {
            "type": "object",
            "required": ["to", "subject", "text"],
            "additionalProperties": False,
            "properties": {
                "to": {"type": "string", "format": "email", "maxLength": 320},
                "subject": {"type": "string", "minLength": 1, "maxLength": 300},
                "text": {"type": "string", "minLength": 1, "maxLength": 50_000},
                "reply_to": {"type": "string", "format": "email", "maxLength": 320},
            },
        },
        "returns": ["mail_id"],
    },
    "webhook.post": {
        "name": "Post to a web address",
        "summary": "POSTs JSON, signed with a secret shown once. Sends the event if no body is given.",
        "input": {
            "type": "object",
            "required": ["url"],
            "additionalProperties": False,
            "properties": {
                "url": {"type": "string", "format": "uri", "maxLength": 2000},
                "body": {"type": "object"},
            },
        },
        "returns": ["status", "response"],
    },
    "wait": {
        "name": "Wait",
        "summary": "Waits before the next step, for up to 30 days.",
        "input": {
            "type": "object",
            "required": ["amount", "unit"],
            "additionalProperties": False,
            "properties": {
                "amount": {"type": "integer", "minimum": 1, "maximum": 43_200},
                "unit": {"type": "string", "enum": ["minutes", "hours", "days"]},
            },
        },
        "returns": ["until"],
    },
    "notify": {
        "name": "Tell people in Needs attention",
        "summary": "Adds an item to Needs attention for owners, admins or chosen people.",
        "input": {
            "type": "object",
            "required": ["to", "text"],
            "additionalProperties": False,
            "properties": {
                "to": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 50,
                    "items": {"type": "string", "maxLength": 40},
                },
                "text": {"type": "string", "minLength": 1, "maxLength": 120},
                "detail": {"type": "string", "maxLength": 200},
                "link": {"type": "string", "maxLength": 300},
            },
        },
        "returns": ["told"],
    },
}

_UNIT = {"minutes": 60, "hours": 3600, "days": 86400}

# ------------------------------------------------------------------------------ what's saved

Op = Literal[
    "equals", "not_equals", "contains", "not_contains", "is_empty", "is_not_empty", "greater_than",
    "less_than",
]  # fmt: skip
NO_VALUE = ("is_empty", "is_not_empty")


class Condition(Strict):
    field: Annotated[str, Field(min_length=1, max_length=200)]
    """A path into the event, like `event.form_id` or `event.customer.email`."""
    op: Op
    value: Any = None


class Trigger(Strict):
    app: Annotated[str, Field(min_length=1, max_length=40)]
    event: Annotated[str, Field(min_length=1, max_length=60)]
    conditions: Annotated[list[Condition], Field(max_length=10)] = Field(default_factory=list)


class Step(Strict):
    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,30}$")]
    app: Annotated[str, Field(min_length=1, max_length=40)]
    action: Annotated[str, Field(min_length=1, max_length=60)]
    input: dict[str, Any] = Field(default_factory=dict)


class AutomationIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    trigger: Trigger
    steps: Annotated[list[Step], Field(min_length=1, max_length=MAX_STEPS)]
    status: Literal["on", "paused"] = "on"


class Invalid(Exception):
    """The automation can't be saved; `problems` says why, in words for the owner."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Author:
    user_id: str
    role: str  # in the hub: owner or admin


# ------------------------------------------------------------------------------ helpers


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _dump(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) > STORE_LIMIT:
        return json.dumps({"_truncated": text[: STORE_LIMIT - 100]})
    return text


def _pending(value: Any) -> bool:
    return isinstance(value, str) and "{{" in value


def action_of(conn: sqlite3.Connection, account_id: str, slug: str, action: str) -> dict[str, Any] | None:
    """The action as declared: {name, input (schema), returns, roles, app (the row or None)}."""
    if slug == HUB:
        built_in = BUILT_INS.get(action)
        return {**built_in, "roles": None, "app": None} if built_in else None
    app = apps.app_by_slug(conn, account_id, slug)
    if app is None:
        return None
    declared = next((a for a in apps.manifest_of(app).actions if a.id == action), None)
    if declared is None:
        return None
    return {
        "name": declared.name,
        "input": declared.input if isinstance(declared.input, dict) else {},
        "returns": declared.returns,
        "roles": declared.roles,
        "app": app,
    }


def may_use(conn: sqlite3.Connection, author: Author, slug: str, roles: list[str] | None) -> bool:
    """Whether the author may use an action of this app (design §6.3)."""
    if author.role not in ("owner", "admin"):
        return False
    if slug == HUB:
        return True
    role = apps.grants_for_user(conn, author.user_id).get(slug)
    return role is not None and (roles is None or role in roles)


def _app_name(conn: sqlite3.Connection, account_id: str, slug: str) -> str:
    if slug == HUB:
        return "StudioHub"
    app = apps.app_by_slug(conn, account_id, slug)
    return str(app["name"]) if app is not None else slug


# ------------------------------------------------------------------------------ checking a save


def check(conn: sqlite3.Connection, account_id: str, author: Author, body: AutomationIn) -> None:
    """Raise Invalid with every problem found, or return if it can be saved."""
    problems: list[str] = []
    trigger_app = apps.app_by_slug(conn, account_id, body.trigger.app)
    example: dict[str, Any] = {}
    if trigger_app is None:
        problems.append(f"Trigger: there's no app {body.trigger.app!r} here")
    else:
        events = apps.manifest_of(trigger_app).events
        declared = next((e for e in events if e.type == body.trigger.event), None)
        if declared is None:
            problems.append(f"Trigger: {trigger_app['name']} doesn't report {body.trigger.event!r}")
        else:
            example = declared.example
        if not may_use(conn, author, body.trigger.app, None):
            problems.append(f"Trigger: you need access to {trigger_app['name']} to use its events")
    for i, condition in enumerate(body.trigger.conditions, 1):
        try:
            parsed = placeholders.parse_one(condition.field.removeprefix("{{").removesuffix("}}"))
        except placeholders.PlaceholderError as exc:
            problems.append(f"Condition {i}: {exc}")
            continue
        if parsed.root != "event" or parsed.filters:
            problems.append(f"Condition {i}: the field is a part of the event, like event.form_id")
        if condition.op not in NO_VALUE and condition.value is None:
            problems.append(f"Condition {i}: needs a value to compare with")

    returns: dict[str, list[str]] = {}
    seen: set[str] = set()
    for i, step in enumerate(body.steps, 1):
        label = f"Step {i} ({step.name})"
        if step.name in seen:
            problems.append(f"{label}: another step has this name")
        seen.add(step.name)
        declared_action = action_of(conn, account_id, step.app, step.action)
        if declared_action is None:
            app_name = _app_name(conn, account_id, step.app)
            problems.append(f"{label}: {app_name} has no action {step.action!r}")
            continue
        if not may_use(conn, author, step.app, declared_action["roles"]):
            problems.append(
                f"{label}: your role in {_app_name(conn, account_id, step.app)} doesn't allow"
                f" {declared_action['name'].lower()}"
            )
        try:
            found = placeholders.find(step.input)
        except placeholders.PlaceholderError as exc:
            problems.append(f"{label}: {exc}")
            found = []
        for ph in found:
            problem = _placeholder_problem(ph, example, returns)
            if problem:
                problems.append(f"{label}: {problem}")
        problems += [
            f"{label}: {p}" for p in schemacheck.check(step.input, declared_action["input"], pending=_pending)
        ]
        if step.app == HUB:
            problems += [f"{label}: {p}" for p in _built_in_problems(step)]
        returns[step.name] = list(declared_action["returns"])
    if problems:
        raise Invalid(problems)


_ENVELOPE = ("id", "type", "app", "occurred_at", "actor", "link")


def _placeholder_problem(
    ph: placeholders.Placeholder, example: dict[str, Any], returns: dict[str, list[str]]
) -> str:
    if ph.root == "event":
        field = ph.path[1]
        if example and field not in example and field not in _ENVELOPE:
            return f"{{{{{ph.text}}}}}: the event has no {field!r}"
        return ""
    step = ph.path[1]
    if step not in returns:
        return f"{{{{{ph.text}}}}}: there's no earlier step called {step!r}"
    if len(ph.path) > 2 and returns[step] and ph.path[2] not in returns[step]:
        return f"{{{{{ph.text}}}}}: {step} gives back {', '.join(returns[step])}"
    return ""


def _built_in_problems(step: Step) -> list[str]:
    if step.action == "webhook.post":
        url = step.input.get("url")
        if _pending(url):
            return ["the address must be written out, not a placeholder"]
        if isinstance(url, str):
            try:
                _, host, _, _ = webhooks.check_url(url, hosted=False)
            except webhooks.WebhookError as exc:
                return [str(exc)]
            if webhooks.private_literal(host):
                return ["the address must be on the internet, not a private or local one"]
    if step.action == "wait":
        amount, unit = step.input.get("amount"), step.input.get("unit")
        if isinstance(amount, int) and unit in _UNIT and amount * _UNIT[unit] > WAIT_LIMIT.total_seconds():
            return ["a wait can be 30 days at most"]
    if step.action == "notify":
        link = step.input.get("link")
        if isinstance(link, str) and not _pending(link) and not _internal(link):
            return ["the link must be a page here, starting with /"]
    return []


def _internal(link: str) -> bool:
    return link.startswith("/") and not link.startswith("//") and "\\" not in link


# ------------------------------------------------------------------------------ saving


def save(
    conn: sqlite3.Connection,
    account_id: str,
    author: Author,
    body: AutomationIn,
    automation_id: str | None = None,
) -> tuple[str, dict[str, str]]:
    """Create or replace an automation (inside the caller's transaction), after check().
    Returns its id and the new webhook secrets by step name: shown once, never again."""
    check(conn, account_id, author, body)
    kept: dict[str, str] = {}
    if automation_id is None:
        automation_id = new_id("automation")
        conn.execute(
            "INSERT INTO automations (id, account_id, name, trigger_app, trigger_event, conditions,"
            " status, author_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                automation_id, account_id, body.name, body.trigger.app, body.trigger.event,
                json.dumps([c.model_dump() for c in body.trigger.conditions]), body.status,
                author.user_id, now(), now(),
            ),
        )  # fmt: skip
    else:
        # A webhook step keeps its secret, so whoever receives it doesn't need the new one.
        kept = {
            r["name"]: r["secret"]
            for r in conn.execute(
                "SELECT name, secret FROM automation_steps WHERE automation_id = ?"
                " AND action = 'webhook.post'",
                (automation_id,),
            )
        }
        conn.execute(
            "UPDATE automations SET name = ?, trigger_app = ?, trigger_event = ?, conditions = ?,"
            " status = ?, author_id = ?, updated_at = ? WHERE id = ? AND account_id = ?",
            (
                body.name, body.trigger.app, body.trigger.event,
                json.dumps([c.model_dump() for c in body.trigger.conditions]), body.status,
                author.user_id, now(), automation_id, account_id,
            ),
        )  # fmt: skip
        conn.execute("DELETE FROM automation_steps WHERE automation_id = ?", (automation_id,))
    new_secrets: dict[str, str] = {}
    for position, step in enumerate(body.steps, 1):
        secret = ""
        if step.app == HUB and step.action == "webhook.post":
            secret = kept.get(step.name) or ""
            if not secret:
                secret = "whsec_" + secrets.token_urlsafe(32)
                new_secrets[step.name] = secret
        conn.execute(
            "INSERT INTO automation_steps (automation_id, position, name, app, action, input, secret)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (automation_id, position, step.name, step.app, step.action, json.dumps(step.input), secret),
        )
    return automation_id, new_secrets


def public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    steps = conn.execute(
        "SELECT name, app, action, input FROM automation_steps WHERE automation_id = ? ORDER BY position",
        (row["id"],),
    ).fetchall()
    author = conn.execute("SELECT name FROM users WHERE id = ?", (row["author_id"],)).fetchone()
    last = conn.execute(
        "SELECT status, created_at FROM automation_runs WHERE automation_id = ? ORDER BY created_at DESC"
        " LIMIT 1",
        (row["id"],),
    ).fetchone()
    return {
        "id": row["id"],
        "name": row["name"],
        "status": row["status"],
        "trigger": {
            "app": row["trigger_app"],
            "event": row["trigger_event"],
            "conditions": json.loads(row["conditions"]),
        },
        "steps": [
            {"name": s["name"], "app": s["app"], "action": s["action"], "input": json.loads(s["input"])}
            for s in steps
        ],
        "author": author["name"] if author else None,
        "recipe": row["recipe"] or None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "last_run": {"status": last["status"], "at": last["created_at"]} if last else None,
    }


# ------------------------------------------------------------------------------ events in


_YES_NO = {"yes": True, "no": False, "true": True, "false": False}


def _holds(condition: dict[str, Any], event: dict[str, Any]) -> bool:
    try:
        path = placeholders.parse_one(str(condition["field"]).removeprefix("{{").removesuffix("}}")).path
    except placeholders.PlaceholderError:
        return False
    value = placeholders.lookup({"event": event}, path)
    op, wanted = condition["op"], condition.get("value")
    if isinstance(value, bool) and isinstance(wanted, str) and wanted.strip().lower() in _YES_NO:
        wanted = _YES_NO[wanted.strip().lower()]  # a tick box compared with "yes" or "no"
    if op == "is_empty":
        return value in (None, "", [], {})
    if op == "is_not_empty":
        return value not in (None, "", [], {})
    if op in ("equals", "not_equals"):
        same = value == wanted or (
            value is not None and wanted is not None and str(value).lower() == str(wanted).lower()
        )
        return same if op == "equals" else not same
    if op in ("contains", "not_contains"):
        if isinstance(value, list):
            inside = wanted in value or str(wanted).lower() in [str(v).lower() for v in value]
        else:
            inside = value is not None and str(wanted).lower() in str(value).lower()
        return inside if op == "contains" else not inside
    try:
        number, limit = float(value), float(wanted)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return number > limit if op == "greater_than" else number < limit


def _started_last_hour(conn: sqlite3.Connection, account_id: str, at: datetime) -> int:
    count: int = conn.execute(
        "SELECT COUNT(*) FROM automation_runs WHERE account_id = ? AND started_at > ?",
        (account_id, _iso(at - timedelta(hours=1))),
    ).fetchone()[0]
    return count


def on_event(
    conn: sqlite3.Connection,
    account_id: str,
    app: sqlite3.Row,
    event: dict[str, Any],
    *,
    event_id: str | None = None,
    caused_by: str | None = None,
    at: datetime | None = None,
) -> list[str]:
    """Start a run for each automation this event sets off. Inside the caller's transaction.
    `event` is {id, type, app, occurred_at, actor, data, link}. Returns the new runs' ids."""
    moment = at or datetime.now(UTC)
    paused = conn.execute("SELECT automations_paused FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if paused is None or paused["automations_paused"]:
        return []
    found = conn.execute(
        "SELECT * FROM automations WHERE account_id = ? AND trigger_app = ? AND trigger_event = ?"
        " AND status = 'on' ORDER BY created_at",
        (account_id, app["slug"], event["type"]),
    ).fetchall()
    if not found:
        return []
    parent = (
        conn.execute(
            "SELECT id, automation_id, depth FROM automation_runs WHERE id = ?", (caused_by,)
        ).fetchone()
        if caused_by
        else None
    )
    depth = parent["depth"] + 1 if parent else 1
    started = []
    for automation in found:
        if not all(_holds(c, event) for c in json.loads(automation["conditions"])):
            continue
        status, error = "running", ""
        if parent is not None and parent["automation_id"] == automation["id"]:
            status, error = "stopped", "Stopped: this run's own step set it off again"
        elif depth > MAX_DEPTH:
            status, error = (
                "stopped",
                f"Stopped: automations were setting each other off ({MAX_DEPTH} in a row is the most)",
            )
        elif _started_last_hour(conn, account_id, moment) >= RUNS_PER_HOUR:
            status = "queued"
        run_id = _create_run(conn, automation, event, event_id, caused_by, depth, status, error, moment)
        started.append(run_id)
        if status == "stopped":
            log.warning("Automation %s: %s", automation["id"], error)
    return started


def _create_run(
    conn: sqlite3.Connection, automation: sqlite3.Row, event: dict[str, Any], event_id: str | None,
    caused_by: str | None, depth: int, status: str, error: str, at: datetime,
) -> str:  # fmt: skip
    run_id = new_id("run")
    running = status == "running"
    conn.execute(
        "INSERT INTO automation_runs (id, automation_id, account_id, event_id, event, caused_by, depth,"
        " status, error, created_at, started_at, finished_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run_id, automation["id"], automation["account_id"], event_id, _dump(event), caused_by, depth,
            status, error, _iso(at), _iso(at) if running else None, _iso(at) if status == "stopped" else None,
        ),
    )  # fmt: skip
    if status == "stopped":
        return run_id
    for step in conn.execute(
        "SELECT * FROM automation_steps WHERE automation_id = ? ORDER BY position", (automation["id"],)
    ).fetchall():
        conn.execute(
            "INSERT INTO automation_run_steps (run_id, position, name, app, action, template,"
            " next_attempt_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                run_id, step["position"], step["name"], step["app"], step["action"], step["input"],
                _iso(at) if running and step["position"] == 1 else None,
            ),
        )  # fmt: skip
    return run_id


def start_queued(conn: sqlite3.Connection, at: datetime) -> int:
    """Start runs that waited for the hourly limit, oldest first, as room frees up."""
    started = 0
    accounts = conn.execute(
        "SELECT DISTINCT account_id FROM automation_runs WHERE status = 'queued'"
    ).fetchall()
    for row in accounts:
        room = RUNS_PER_HOUR - _started_last_hour(conn, row["account_id"], at)
        if room <= 0:
            continue
        with transaction(conn):
            for run in conn.execute(
                "SELECT id FROM automation_runs WHERE account_id = ? AND status = 'queued'"
                " ORDER BY created_at LIMIT ?",
                (row["account_id"], room),
            ).fetchall():
                conn.execute(
                    "UPDATE automation_runs SET status = 'running', started_at = ? WHERE id = ?",
                    (_iso(at), run["id"]),
                )
                conn.execute(
                    "UPDATE automation_run_steps SET next_attempt_at = ? WHERE run_id = ? AND position ="
                    " (SELECT MIN(position) FROM automation_run_steps WHERE run_id = ?)",
                    (_iso(at), run["id"], run["id"]),
                )
                started += 1
    return started


# ------------------------------------------------------------------------------ running steps


class Retry(Exception):
    """Worth trying again later (an app that's down, a timeout)."""


class Stop(Exception):
    """Trying again won't help until something changes: the run stops here."""


@dataclass
class Waiting:
    until: datetime


@dataclass
class Engine:
    """What a step needs from outside: calls to apps, posts to the web. Swapped in tests."""

    settings: Settings
    transport: Transport
    post: webhooks.Poster


def run_due(engine: Engine, conn: sqlite3.Connection, at: datetime | None = None, batch: int = 20) -> int:
    """Run the steps that are due. Returns how many were tried."""
    moment = at or datetime.now(UTC)
    start_queued(conn, moment)
    due = conn.execute(
        "SELECT s.run_id, s.position FROM automation_run_steps s JOIN automation_runs r ON r.id = s.run_id"
        " WHERE s.status IN ('pending', 'waiting') AND s.next_attempt_at IS NOT NULL"
        " AND s.next_attempt_at <= ? AND r.status = 'running' ORDER BY s.next_attempt_at LIMIT ?",
        (_iso(moment), batch),
    ).fetchall()
    for row in due:
        try:
            run_step(engine, conn, row["run_id"], row["position"], moment)
        except Exception:
            log.exception("Automation step %s:%s broke", row["run_id"], row["position"])
    return len(due)


def run_step(engine: Engine, conn: sqlite3.Connection, run_id: str, position: int, at: datetime) -> None:
    run = conn.execute("SELECT * FROM automation_runs WHERE id = ?", (run_id,)).fetchone()
    step = conn.execute(
        "SELECT * FROM automation_run_steps WHERE run_id = ? AND position = ?", (run_id, position)
    ).fetchone()
    automation = conn.execute("SELECT * FROM automations WHERE id = ?", (run["automation_id"],)).fetchone()
    account = conn.execute("SELECT * FROM accounts WHERE id = ?", (run["account_id"],)).fetchone()
    if automation["status"] == "paused" or account["automations_paused"]:
        with transaction(conn):
            conn.execute(
                "UPDATE automation_run_steps SET next_attempt_at = ? WHERE run_id = ? AND position = ?",
                (_iso(at + PAUSED_RECHECK), run_id, position),
            )
        return
    if step["status"] == "waiting":
        _finish_step(conn, run, step, json.loads(step["output"] or "{}"), at)
        return
    given: dict[str, Any] | None = None
    try:
        given = _input(conn, run, step)
        result = _do(engine, conn, automation, account, run, step, given, at)
    except Retry as exc:
        _retry(conn, run, step, given, str(exc), at)
        return
    except (Stop, placeholders.PlaceholderError) as exc:
        _fail(conn, run, step, given, str(exc), at)
        return
    except Exception as exc:
        log.exception("Automation step %s:%s broke", run_id, position)
        _retry(conn, run, step, given, f"Something went wrong in the hub: {exc}", at)
        return
    if isinstance(result, Waiting):
        with transaction(conn):
            conn.execute(
                "UPDATE automation_run_steps SET status = 'waiting', input = ?, output = ?, attempts ="
                " attempts + 1, started_at = COALESCE(started_at, ?), next_attempt_at = ?, error = ''"
                " WHERE run_id = ? AND position = ?",
                (
                    _dump(given), _dump({"until": _iso(result.until)}), _iso(at), _iso(result.until),
                    run_id, position,
                ),
            )  # fmt: skip
        return
    _finish_step(conn, run, step, result, at, given)


def _input(conn: sqlite3.Connection, run: sqlite3.Row, step: sqlite3.Row) -> dict[str, Any]:
    context = {"event": json.loads(run["event"]), "steps": _outputs(conn, run["id"], step["position"])}
    filled = placeholders.render(json.loads(step["template"]), context)
    return filled if isinstance(filled, dict) else {}


def _outputs(conn: sqlite3.Connection, run_id: str, before: int) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT name, status, output FROM automation_run_steps WHERE run_id = ? AND position < ?",
        (run_id, before),
    ).fetchall()
    return {r["name"]: json.loads(r["output"]) if r["output"] else {} for r in rows}


def _do(
    engine: Engine, conn: sqlite3.Connection, automation: sqlite3.Row, account: sqlite3.Row,
    run: sqlite3.Row, step: sqlite3.Row, given: dict[str, Any], at: datetime,
) -> dict[str, Any] | Waiting:  # fmt: skip
    author = _author(conn, automation)
    declared = action_of(conn, account["id"], step["app"], step["action"])
    if declared is None:
        raise Stop(f"{_app_name(conn, account['id'], step['app'])} no longer offers {step['action']!r}")
    if author is None or not may_use(conn, author, step["app"], declared["roles"]):
        raise Stop(
            "The person who saved this automation no longer has a role that allows this step."
            " Someone who does can open it and save it again."
        )
    problems = schemacheck.check(given, declared["input"])
    if problems:
        raise Stop("; ".join(problems[:5]))
    key = f"{run['id']}:{step['position']}"
    if step["app"] == HUB:
        return _built_in(engine, conn, automation, account, run, step, given, key, at)
    return _call_app(engine, conn, declared["app"], account, automation, run, step["action"], given, key)


def _author(conn: sqlite3.Connection, automation: sqlite3.Row) -> Author | None:
    row = conn.execute(
        "SELECT u.id, r.role, u.status FROM users u JOIN account_roles r ON r.user_id = u.id"
        " WHERE u.id = ? AND u.account_id = ?",
        (automation["author_id"], automation["account_id"]),
    ).fetchone()
    if row is None or row["status"] != "active":
        return None
    return Author(row["id"], row["role"])


def _classify(status: int, reply: bytes, where: str) -> None:
    """Raise for anything but a 2xx: Retry when waiting could fix it, Stop when it can't."""
    if 200 <= status < 300:
        return
    detail = _reason(reply)
    if status == 0 or status in (401, 403, 408, 409, 425, 429) or status >= 500:
        raise Retry(f"{where} answered {status or 'nothing'}{detail}")
    if status == 404:
        raise Stop(f"{where} answered 404: it may need updating to a version that takes this action{detail}")
    raise Stop(f"{where} said no ({status}){detail}")


def _reason(reply: bytes) -> str:
    text = reply[:400].decode(errors="replace").strip()
    try:
        body = json.loads(text)
        if isinstance(body, dict):
            text = str(body.get("detail") or body.get("title") or body.get("error") or text)
    except ValueError:
        pass
    return f": {text[:300]}" if text else ""


def _call_app(
    engine: Engine, conn: sqlite3.Connection, app: sqlite3.Row, account: sqlite3.Row,
    automation: sqlite3.Row, run: sqlite3.Row, action: str, given: dict[str, Any], key: str,
) -> dict[str, Any]:  # fmt: skip
    install = conn.execute("SELECT install_id FROM install").fetchone()["install_id"]
    token = jws.sign(
        ensure_signing_key(engine.settings),
        {
            "iss": install, "aud": app["slug"], "sub": "studiohub",
            "run": run["id"], "automation": automation["name"][:100],
        },
    )  # fmt: skip
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Idempotency-Key": key,
    }
    url = f"{app['upstream'].rstrip('/')}/_studio/accounts/{account['username']}/actions/{action}"
    try:
        status, reply = engine.transport("POST", url, headers, json.dumps(given).encode())
    except (OSError, urllib.error.URLError) as exc:
        raise Retry(f"Couldn't reach {app['name']}: {exc}") from exc
    _classify(status, reply, app["name"])
    try:
        output = json.loads(reply) if reply.strip() else {}
    except ValueError as exc:
        raise Retry(f"{app['name']} gave an answer that isn't JSON") from exc
    return output if isinstance(output, dict) else {"result": output}


def _built_in(
    engine: Engine, conn: sqlite3.Connection, automation: sqlite3.Row, account: sqlite3.Row,
    run: sqlite3.Row, step: sqlite3.Row, given: dict[str, Any], key: str, at: datetime,
) -> dict[str, Any] | Waiting:  # fmt: skip
    action = step["action"]
    if action == "wait":
        until = at + timedelta(seconds=int(given["amount"]) * _UNIT[str(given["unit"])])
        if until - at > WAIT_LIMIT:
            raise Stop("A wait can be 30 days at most")
        return Waiting(until)
    if action == "email.send":
        from studioapps.mail import MailError, Message

        from . import appmail

        message = Message(
            to=str(given["to"]), subject=str(given["subject"]), text=str(given["text"]),
            reply_to=str(given.get("reply_to", "")),
        )  # fmt: skip
        try:
            with transaction(conn):
                # Queued once: a retry after this point finds the step already done.
                mail_id = appmail.queue(conn, account["id"], None, message)
                _mark_done(conn, run, step, {"mail_id": mail_id}, at, given)
        except MailError as exc:
            raise Stop(str(exc)) from exc
        return _ALREADY_DONE
    if action == "notify":
        with transaction(conn):
            _mark_done(conn, run, step, _notify(conn, account["id"], run["id"], given), at, given)
        return _ALREADY_DONE
    if action == "webhook.post":
        secret = conn.execute(
            "SELECT secret FROM automation_steps WHERE automation_id = ? AND name = ? AND action = ?",
            (automation["id"], step["name"], action),
        ).fetchone()
        if secret is None:
            raise Stop("This step was taken out of the automation")
        body = given.get("body")
        payload = json.dumps(body if body is not None else json.loads(run["event"])).encode()
        try:
            status, reply = engine.post(
                str(given["url"]), payload, webhooks.signed_headers(secret["secret"], payload, key)
            )
        except webhooks.WebhookError as exc:
            raise Stop(str(exc)) from exc
        except (OSError, ConnectionError, TimeoutError) as exc:
            raise Retry(f"Couldn't reach the address: {exc}") from exc
        _classify(status, reply, "The address")
        try:
            response: Any = json.loads(reply) if reply.strip() else None
        except ValueError:
            response = reply[:2000].decode(errors="replace")
        return {"status": status, "response": response}
    raise Stop(f"Unknown action {action!r}")


_ALREADY_DONE: dict[str, Any] = {"_done": True}


def _notify(conn: sqlite3.Connection, account_id: str, run_id: str, given: dict[str, Any]) -> dict[str, Any]:
    wanted = {str(t) for t in given["to"]}
    users = conn.execute(
        "SELECT u.id, r.role FROM users u JOIN account_roles r ON r.user_id = u.id"
        " WHERE u.account_id = ? AND u.status = 'active'",
        (account_id,),
    ).fetchall()
    told = [
        u["id"]
        for u in users
        if u["id"] in wanted
        or ("owners" in wanted and u["role"] == "owner")
        or ("admins" in wanted and u["role"] in ("owner", "admin"))
    ]
    if not told:
        raise Stop("Nobody to tell: choose owners, admins or people in this account")
    link = str(given.get("link") or "")
    for user_id in told:  # inside the caller's transaction, with the step marked done
        conn.execute(
                "INSERT INTO automation_notices (id, account_id, user_id, run_id, title, detail, link,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_id("notice"), account_id, user_id, run_id, str(given["text"])[:120],
                    str(given.get("detail", ""))[:200], link if _internal(link) else "", now(),
                ),
            )  # fmt: skip
    return {"told": len(told)}


def _mark_done(
    conn: sqlite3.Connection, run: sqlite3.Row, step: sqlite3.Row, output: dict[str, Any], at: datetime,
    given: dict[str, Any] | None = None,
) -> None:  # fmt: skip
    """Mark the step done and set the next one going, or finish the run. Inside a transaction."""
    conn.execute(
        "UPDATE automation_run_steps SET status = 'done', output = ?, input = COALESCE(?, input), error = '',"
        " attempts = attempts + 1, started_at = COALESCE(started_at, ?), finished_at = ?,"
        " next_attempt_at = NULL WHERE run_id = ? AND position = ?",
        (
            _dump(output), _dump(given) if given is not None else None, _iso(at), _iso(at), run["id"],
            step["position"],
        ),
    )  # fmt: skip
    _advance(conn, run["id"], step["position"], at)


def _advance(conn: sqlite3.Connection, run_id: str, after: int, at: datetime) -> None:
    following = conn.execute(
        "SELECT position FROM automation_run_steps WHERE run_id = ? AND position > ? ORDER BY position"
        " LIMIT 1",
        (run_id, after),
    ).fetchone()
    if following is None:
        conn.execute(
            "UPDATE automation_runs SET status = 'done', error = '', finished_at = ? WHERE id = ?",
            (_iso(at), run_id),
        )
    else:
        conn.execute(
            "UPDATE automation_run_steps SET next_attempt_at = ? WHERE run_id = ? AND position = ?",
            (_iso(at), run_id, following["position"]),
        )


def _finish_step(
    conn: sqlite3.Connection, run: sqlite3.Row, step: sqlite3.Row, output: dict[str, Any], at: datetime,
    given: dict[str, Any] | None = None,
) -> None:  # fmt: skip
    if output is _ALREADY_DONE:
        return
    with transaction(conn):
        _mark_done(conn, run, step, output, at, given)


def _retry(
    conn: sqlite3.Connection, run: sqlite3.Row, step: sqlite3.Row, given: dict[str, Any] | None, error: str,
    at: datetime,
) -> None:  # fmt: skip
    attempts = step["attempts"] + 1
    if attempts > len(BACKOFF):
        _fail(conn, run, step, given, f"Gave up after {attempts} tries. {error}", at)
        return
    with transaction(conn):
        conn.execute(
            "UPDATE automation_run_steps SET attempts = ?, error = ?, input = COALESCE(?, input),"
            " started_at = COALESCE(started_at, ?), next_attempt_at = ? WHERE run_id = ? AND position = ?",
            (
                attempts, error[:1000], _dump(given) if given is not None else None, _iso(at),
                _iso(at + timedelta(seconds=BACKOFF[attempts - 1])), run["id"], step["position"],
            ),
        )  # fmt: skip


def _fail(
    conn: sqlite3.Connection, run: sqlite3.Row, step: sqlite3.Row, given: dict[str, Any] | None, error: str,
    at: datetime,
) -> None:  # fmt: skip
    with transaction(conn):
        conn.execute(
            "UPDATE automation_run_steps SET status = 'failed', attempts = attempts + 1, error = ?,"
            " input = COALESCE(?, input), started_at = COALESCE(started_at, ?), finished_at = ?,"
            " next_attempt_at = NULL WHERE run_id = ? AND position = ?",
            (
                error[:1000], _dump(given) if given is not None else None, _iso(at), _iso(at), run["id"],
                step["position"],
            ),
        )  # fmt: skip
        conn.execute(
            "UPDATE automation_runs SET status = 'failed', error = ?, finished_at = ?, dismissed_at = NULL"
            " WHERE id = ?",
            (f"Step {step['position']} ({step['name']}): {error}"[:1000], _iso(at), run["id"]),
        )
    log.info("Automation run %s stopped at step %s: %s", run["id"], step["position"], error)


# ------------------------------------------------------------------------------ retry and skip


class NotPossible(Exception):
    pass


def _failed_step(conn: sqlite3.Connection, run_id: str, position: int) -> tuple[sqlite3.Row, sqlite3.Row]:
    run = conn.execute("SELECT * FROM automation_runs WHERE id = ?", (run_id,)).fetchone()
    if run is None or run["status"] != "failed":
        raise NotPossible("Only a run that stopped at a step can be retried or skipped")
    failed = conn.execute(
        "SELECT * FROM automation_run_steps WHERE run_id = ? AND status = 'failed'", (run_id,)
    ).fetchone()
    step = conn.execute(
        "SELECT * FROM automation_run_steps WHERE run_id = ? AND position = ?", (run_id, position)
    ).fetchone()
    if step is None or failed is None or position > failed["position"]:
        raise NotPossible("Choose the step it stopped at, or one before it")
    return run, step


def retry_from(conn: sqlite3.Connection, run_id: str, position: int, at: datetime | None = None) -> None:
    """Run again from this step (inside the caller's transaction). Steps keep their idempotency
    keys, so an app that already did one hands back what it did instead of doing it twice."""
    moment = at or datetime.now(UTC)
    _failed_step(conn, run_id, position)
    conn.execute(
        "UPDATE automation_run_steps SET status = 'pending', input = NULL, output = NULL, error = '',"
        " attempts = 0, started_at = NULL, finished_at = NULL,"
        " next_attempt_at = CASE WHEN position = ? THEN ? ELSE NULL END WHERE run_id = ? AND position >= ?",
        (position, _iso(moment), run_id, position),
    )
    conn.execute(
        "UPDATE automation_runs SET status = 'running', error = '', finished_at = NULL,"
        " started_at = COALESCE(started_at, ?) WHERE id = ?",
        (_iso(moment), run_id),
    )


def skip(conn: sqlite3.Connection, run_id: str, position: int, at: datetime | None = None) -> None:
    """Carry on as if the stopped step had done nothing (inside the caller's transaction)."""
    moment = at or datetime.now(UTC)
    _, step = _failed_step(conn, run_id, position)
    if step["status"] != "failed":
        raise NotPossible("Only the step it stopped at can be skipped")
    conn.execute(
        "UPDATE automation_run_steps SET status = 'skipped', output = '{}', finished_at = ?,"
        " next_attempt_at = NULL WHERE run_id = ? AND position = ?",
        (_iso(moment), run_id, position),
    )
    conn.execute(
        "UPDATE automation_runs SET status = 'running', error = '', finished_at = NULL WHERE id = ?",
        (run_id,),
    )
    _advance(conn, run_id, position, moment)


# ------------------------------------------------------------------------------ reading runs

_HIDDEN = "Details are hidden: this run uses apps you can't open."


def visible_to(conn: sqlite3.Connection, run: sqlite3.Row, user_id: str) -> bool:
    """Whether this person may see what a run carried: only if they can open every app it touched,
    since a step's input can hold another app's data (design §4.2: the hub never shows records
    someone couldn't open themselves)."""
    granted = apps.grants_for_user(conn, user_id)
    automation = conn.execute(
        "SELECT trigger_app FROM automations WHERE id = ?", (run["automation_id"],)
    ).fetchone()
    touched = {automation["trigger_app"]} if automation else set()
    touched |= {
        r["app"] for r in conn.execute("SELECT app FROM automation_run_steps WHERE run_id = ?", (run["id"],))
    }
    return all(slug == HUB or slug in granted for slug in touched)


def run_public(
    conn: sqlite3.Connection, run: sqlite3.Row, *, steps: bool = False, visible: bool = True
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": run["id"],
        "automation_id": run["automation_id"],
        "status": run["status"],
        "error": run["error"] if visible else _HIDDEN if run["error"] else "",
        "hidden": not visible,
        "depth": run["depth"],
        "caused_by": run["caused_by"],
        "created_at": run["created_at"],
        "started_at": run["started_at"],
        "finished_at": run["finished_at"],
    }
    if steps:
        result["event"] = json.loads(run["event"]) if visible else None
        result["steps"] = [
            {
                "position": s["position"],
                "name": s["name"],
                "app": s["app"],
                "action": s["action"],
                "status": s["status"],
                "input": json.loads(s["input"]) if s["input"] and visible else None,
                "output": json.loads(s["output"]) if s["output"] and visible else None,
                "error": s["error"] if visible else _HIDDEN if s["error"] else "",
                "attempts": s["attempts"],
                "next_attempt_at": s["next_attempt_at"],
                "started_at": s["started_at"],
                "finished_at": s["finished_at"],
            }
            for s in conn.execute(
                "SELECT * FROM automation_run_steps WHERE run_id = ? ORDER BY position", (run["id"],)
            ).fetchall()
        ]
    return result


# ------------------------------------------------------------------------------ the catalog


# ------------------------------------------------------------------------------ trying with a sample

SAMPLE_EVENT_ID = "evt_sample"


def _sample_output(step: str, returns: list[str]) -> dict[str, Any]:
    """Stand-ins for what a step gives back, so later steps' placeholders show where they lead."""
    return {field: f"[{field} from {step}]" for field in returns}


def dry_run(conn: sqlite3.Connection, account_id: str, author: Author, body: AutomationIn) -> dict[str, Any]:
    """What the automation would do with its event's example from the app's manifest (design
    §6.5): whether the conditions hold, and each step's input filled in. Nothing is called,
    sent or saved, so it can be tried before it's saved or switched on."""
    try:
        check(conn, account_id, author, body)
        problems: list[str] = []
    except Invalid as exc:
        problems = exc.problems
    trigger_app = apps.app_by_slug(conn, account_id, body.trigger.app)
    declared = None
    if trigger_app is not None:
        events = apps.manifest_of(trigger_app).events
        declared = next((e for e in events if e.type == body.trigger.event), None)
    event = {
        "id": SAMPLE_EVENT_ID,
        "type": body.trigger.event,
        "app": body.trigger.app,
        "occurred_at": now(),
        "actor": None,
        "data": dict(declared.example) if declared else {},
        "link": None,
    }
    conditions = []
    for condition in body.trigger.conditions:
        given = condition.model_dump()
        try:
            path = placeholders.parse_one(condition.field.removeprefix("{{").removesuffix("}}")).path
            actual = placeholders.lookup({"event": event}, path)
        except placeholders.PlaceholderError:
            actual = None
        conditions.append({**given, "actual": actual, "holds": _holds(given, event)})
    outputs: dict[str, Any] = {}
    steps = []
    for position, step in enumerate(body.steps, 1):
        declared_action = action_of(conn, account_id, step.app, step.action)
        result: dict[str, Any] = {
            "position": position,
            "name": step.name,
            "app": step.app,
            "action": step.action,
            "action_name": declared_action["name"] if declared_action else step.action,
            "input": None,
            "error": None,
        }
        try:
            filled = placeholders.render(step.input, {"event": event, "steps": outputs})
            result["input"] = filled if isinstance(filled, dict) else {}
        except placeholders.PlaceholderError as exc:
            result["error"] = str(exc)
        if step.app == HUB and step.action == "webhook.post" and result["input"] is not None:
            result["input"].setdefault("body", event)
        returns = list(declared_action["returns"]) if declared_action else []
        outputs[step.name] = _sample_output(step.name, returns)
        steps.append(result)
    return {
        "example": bool(declared and declared.example),
        "event": event,
        "conditions": conditions,
        "runs": all(c["holds"] for c in conditions),
        "steps": steps,
        "problems": problems,
    }


def catalog(conn: sqlite3.Connection, account_id: str, author: Author) -> dict[str, Any]:
    """Every event and action this account's apps offer, with schemas and examples, and whether
    this person may use each (design §6.1)."""
    granted = apps.grants_for_user(conn, author.user_id)
    listed = []
    for row in apps.account_apps(conn, account_id):
        manifest = apps.manifest_of(row)
        if not manifest.events and not manifest.actions:
            continue
        listed.append(
            {
                "slug": row["slug"],
                "name": row["name"],
                "icon": manifest.icon,
                "role": granted.get(row["slug"]),
                "events": [
                    {
                        "type": e.type,
                        "summary": e.summary,
                        "example": e.example,
                        "allowed": may_use(conn, author, row["slug"], None),
                    }
                    for e in manifest.events
                ],
                "actions": [
                    {
                        "id": a.id,
                        "name": a.name,
                        "input": a.input if isinstance(a.input, dict) else {},
                        "returns": a.returns,
                        "allowed": may_use(conn, author, row["slug"], a.roles),
                    }
                    for a in manifest.actions
                ],
            }
        )
    hub = {
        "slug": HUB,
        "name": "StudioHub",
        "icon": None,
        "role": author.role,
        "events": [],
        "actions": [
            {
                "id": action,
                "name": spec["name"],
                "summary": spec["summary"],
                "input": spec["input"],
                "returns": spec["returns"],
                "allowed": may_use(conn, author, HUB, None),
            }
            for action, spec in BUILT_INS.items()
        ],
    }
    return {
        "apps": [*listed, hub],
        "conditions": list(Op.__args__),  # type: ignore[attr-defined]
        "filters": list(placeholders.FILTERS),
        "limits": {"steps": MAX_STEPS, "depth": MAX_DEPTH, "runs_per_hour": RUNS_PER_HOUR, "wait_days": 30},
    }


# ------------------------------------------------------------------------------ Needs attention


def attention(conn: sqlite3.Connection, account_id: str, user_id: str, role: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for notice in conn.execute(
        "SELECT * FROM automation_notices WHERE user_id = ? ORDER BY created_at DESC LIMIT 20", (user_id,)
    ).fetchall():
        items.append(
            {
                "key": f"notice:{notice['id']}",
                "tone": "accent",
                "title": notice["title"],
                "detail": notice["detail"],
                "href": notice["link"] or "/",
            }
        )
    if role not in ("owner", "admin"):
        return items
    failed = conn.execute(
        "SELECT COUNT(*) FROM automation_runs WHERE account_id = ? AND status IN ('failed', 'stopped')"
        " AND dismissed_at IS NULL",
        (account_id,),
    ).fetchone()[0]
    if failed:
        items.append(
            {
                "key": "automations-failed",
                "tone": "danger",
                "title": f"{failed} automation {'run' if failed == 1 else 'runs'} didn't finish",
                "detail": "See which step stopped and why, then retry it or skip it.",
                "href": "/automations/runs?status=failed",
                "count": failed,
            }
        )
    queued = conn.execute(
        "SELECT COUNT(*) FROM automation_runs WHERE account_id = ? AND status = 'queued'", (account_id,)
    ).fetchone()[0]
    if queued:
        items.append(
            {
                "key": "automations-queued",
                "tone": "warning",
                "title": "Automations are running behind",
                "detail": f"More than {RUNS_PER_HOUR} ran in the last hour; {queued} are waiting their turn.",
                "href": "/automations",
                "count": queued,
            }
        )
    paused = conn.execute("SELECT automations_paused FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if paused and paused["automations_paused"]:
        items.append(
            {
                "key": "automations-paused",
                "tone": "accent",
                "title": "Automations are paused",
                "detail": "Nothing runs until they're switched back on.",
                "href": "/automations",
            }
        )
    return items


def dismiss_notice(conn: sqlite3.Connection, user_id: str, key: str) -> bool:
    """A notice from `notify` goes once it's dismissed. Returns whether `key` was one."""
    if not key.startswith("notice:"):
        return False
    with transaction(conn):
        conn.execute(
            "DELETE FROM automation_notices WHERE id = ? AND user_id = ?",
            (key.removeprefix("notice:"), user_id),
        )
    return True


# ------------------------------------------------------------------------------ housekeeping


def trim(conn: sqlite3.Connection, at: datetime | None = None) -> int:
    """Runs are kept 90 days, notices 30. Call inside a transaction. Returns runs removed."""
    moment = at or datetime.now(UTC)
    gone = conn.execute(
        "DELETE FROM automation_runs WHERE created_at < ? AND status NOT IN ('running', 'queued')",
        (_iso(moment - KEEP),),
    ).rowcount
    conn.execute("DELETE FROM automation_notices WHERE created_at < ?", (_iso(moment - NOTICES_KEEP),))
    return int(gone)
