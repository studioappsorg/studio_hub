"""Bring in existing contacts (iteration F10, design §12.1).

When Contact is installed, the owner can run this once (or again later): the hub asks every other
app that declares `people.list` for its people, a page at a time, and adds or updates each in
Contact with `contact.upsert` (which fills in blanks and never overwrites). People are matched by
email, so someone in three apps is one contact. Apps that declare `people.link` are then told each
person's Contact id, to keep as `contact_id`; apps without it keep matching by email.

The contract for apps (contract 2 actions, through `POST …/actions/{action}`, signed):

- `people.list` `{"after": "<cursor>", "limit": 1 to 500}`
  → `{"people": [Person…], "next": "<cursor>" | null}`
- `people.link` `{"links": [{"email", "contact_id"}…]}` (up to 500) → `{"linked": n}`

Person is the shared shape (design §4.4): `email` (required), `name`, `phone`, `company`, `address`
(`line1`, `line2`, `city`, `region`, `postcode`, `country`), `contact_id` if the app knows it.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any
from urllib.parse import quote

from . import apps, jws
from .config import Settings
from .dashboard import Transport
from .db import connect, now, transaction
from .ids import new_id
from .keys import ensure_signing_key

log = logging.getLogger("studiohub.contacts")

CONTACT = "contact"
PAGE = 200
MAX_PAGES = 500
"""100,000 people per app at most in one run, so a broken cursor can't loop for ever."""


class NotPossible(Exception):
    """Why it can't run, in words."""


def apps_with_people(conn: sqlite3.Connection, account_id: str) -> list[sqlite3.Row]:
    return [
        row
        for row in apps.account_apps(conn, account_id)
        if row["slug"] != CONTACT and any(a.id == "people.list" for a in apps.manifest_of(row).actions)
    ]


def _has(row: sqlite3.Row, action: str) -> bool:
    return any(a.id == action for a in apps.manifest_of(row).actions)


def start(conn: sqlite3.Connection, account_id: str, user_id: str) -> str:
    contact = apps.app_by_slug(conn, account_id, CONTACT)
    if contact is None or not _has(contact, "contact.upsert"):
        raise NotPossible("Install Contact first: it's where everyone is brought together")
    if not apps_with_people(conn, account_id):
        raise NotPossible("None of your apps can list their people yet. Update them under Apps.")
    if conn.execute(
        "SELECT 1 FROM contact_imports WHERE account_id = ? AND status = 'running'", (account_id,)
    ).fetchone():
        raise NotPossible("It's already running")
    run_id = new_id("contact_import")
    conn.execute(
        "INSERT INTO contact_imports (id, account_id, status, started_by, started_at)"
        " VALUES (?, ?, 'running', ?, ?)",
        (run_id, account_id, user_id, now()),
    )
    return run_id


def public(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "status": row["status"],
        "counts": json.loads(row["counts"]),
        "problems": json.loads(row["problems"]),
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


class _Caller:
    def __init__(
        self, settings: Settings, conn: sqlite3.Connection, transport: Transport, account: sqlite3.Row
    ):
        self.settings, self.conn, self.transport, self.account = settings, conn, transport, account
        self.install = conn.execute("SELECT install_id FROM install").fetchone()["install_id"]

    def __call__(self, app: sqlite3.Row, action: str, given: dict[str, Any], key: str) -> dict[str, Any]:
        token = jws.sign(
            ensure_signing_key(self.settings), {"iss": self.install, "aud": app["slug"], "sub": "studiohub"}
        )
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Idempotency-Key": key,
        }
        where = f"/_studio/accounts/{quote(self.account['username'])}/actions/{action}"
        url = app["upstream"].rstrip("/") + where
        status, reply = self.transport("POST", url, headers, json.dumps(given).encode())
        if not 200 <= status < 300:
            raise RuntimeError(f"{app['name']} answered {status or 'nothing'} to {action}")
        answer = json.loads(reply) if reply.strip() else {}
        if not isinstance(answer, dict):
            raise RuntimeError(f"{app['name']} gave an answer that isn't an object")
        return answer


_FIELDS = ("name", "phone", "company")
_ADDRESS = ("line1", "line2", "city", "region", "postcode", "country")


def _upsert_input(person: dict[str, Any], app: sqlite3.Row) -> dict[str, Any] | None:
    email = str(person.get("email") or "").strip().lower()
    if "@" not in email:
        return None
    given: dict[str, Any] = {"email": email, "source": {"app": app["slug"], "id": "", "name": app["name"]}}
    for field in _FIELDS:
        value = str(person.get(field) or "").strip()
        if value:
            given[field] = value[: 200 if field != "phone" else 50]
    address = person.get("address")
    if isinstance(address, dict):
        kept = {
            k: str(address.get(k) or "").strip()[:200] for k in _ADDRESS if str(address.get(k) or "").strip()
        }
        if kept:
            given["address"] = kept
    if person.get("contact_id"):
        given["contact_id"] = str(person["contact_id"])[:40]
    return given


def run(settings: Settings, transport: Transport, run_id: str) -> None:
    """Do the run (in the background: it can take a while for thousands of people)."""
    conn = connect(settings.database_path)
    try:
        _run(settings, conn, transport, run_id)
    except Exception as exc:
        log.exception("bringing in contacts failed")
        with transaction(conn):
            conn.execute(
                "UPDATE contact_imports SET status = 'failed', problems = ?, finished_at = ? WHERE id = ?",
                (json.dumps([f"It stopped: {exc}"]), now(), run_id),
            )
    finally:
        conn.close()


def _run(settings: Settings, conn: sqlite3.Connection, transport: Transport, run_id: str) -> None:
    job = conn.execute("SELECT * FROM contact_imports WHERE id = ?", (run_id,)).fetchone()
    account = conn.execute("SELECT * FROM accounts WHERE id = ?", (job["account_id"],)).fetchone()
    contact = apps.app_by_slug(conn, account["id"], CONTACT)
    if contact is None:
        raise RuntimeError("Contact isn't installed any more")
    call = _Caller(settings, conn, transport, account)
    counts: dict[str, dict[str, int]] = {}
    problems: list[str] = []
    for app in apps_with_people(conn, account["id"]):
        tally = counts.setdefault(app["slug"], {"people": 0, "added": 0, "updated": 0})
        links: list[dict[str, str]] = []
        after: str | None = None
        try:
            for page in range(MAX_PAGES):
                given: dict[str, Any] = {"limit": PAGE, **({"after": after} if after else {})}
                listed = call(app, "people.list", given, f"{run_id}:{app['slug']}:list:{page}")
                for person in listed.get("people") or []:
                    upsert = _upsert_input(person, app) if isinstance(person, dict) else None
                    if upsert is None:
                        continue
                    tally["people"] += 1
                    made = call(
                        contact, "contact.upsert", upsert, f"{run_id}:{app['slug']}:{upsert['email']}"
                    )
                    tally["added" if made.get("created") else "updated"] += 1
                    if made.get("contact_id") and made["contact_id"] != person.get("contact_id"):
                        links.append({"email": upsert["email"], "contact_id": str(made["contact_id"])})
                after = listed.get("next") or None
                if not after:
                    break
            if links and _has(app, "people.link"):
                for i in range(0, len(links), 500):
                    call(
                        app, "people.link", {"links": links[i : i + 500]}, f"{run_id}:{app['slug']}:link:{i}"
                    )
        except (RuntimeError, OSError, ValueError) as exc:
            problems.append(f"{app['name']}: {exc}. The others carried on.")
        with transaction(conn):
            conn.execute("UPDATE contact_imports SET counts = ? WHERE id = ?", (json.dumps(counts), run_id))
    with transaction(conn):
        conn.execute(
            "UPDATE contact_imports SET status = 'done', counts = ?, problems = ?, finished_at = ?"
            " WHERE id = ?",
            (json.dumps(counts), json.dumps(problems), now(), run_id),
        )
