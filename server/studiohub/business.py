"""The business's details, held once by the hub and sent to the apps (design §5).

Each section (profile, branding, regional, tax, sending, website, roles) is defined in
`studioapps.settings`, so the hub and every app agree on the fields. A section the account
hasn't filled in isn't sent: apps keep their own values for it.

A change bumps `accounts.settings_version` and queues a `settings` job for every app the
account uses that declared the section (`uses_settings`). Apps also pull with the last version
they saw. When an app is turned on, the hub first asks for the app's own values, so the owner
can use them (§5.4); nothing is applied until they confirm.
"""

from __future__ import annotations

import json
import sqlite3
from email.utils import parseaddr
from typing import Any

from pydantic import ValidationError
from studioapps.settings import SECRET_FIELDS, SECTIONS, RoleNames, model_for, public_view, validate

from . import apps, jobs
from .accounts import Session
from .db import now
from .ids import new_id

SECTION_NAMES: dict[str, str] = {
    "profile": "Business details",
    "branding": "Logo and colours",
    "regional": "Country, time and money",
    "tax": "Tax",
    "sending": "Sending email",
    "website": "Your website",
    "roles": "Role names",
}

ADMINS_BY_DEFAULT: dict[str, bool] = {s: s not in ("sending", "tax") for s in SECTIONS}
"""Admins may change these unless the owner says otherwise (design §3.5)."""

SENDING_SECRET_APPS = frozenset({"mail", "inbox"})
"""Apps sent the sending section's passwords and keys: Campaign, for its bulk sending (design
§15), and Inbox, whose mail server relays everything through the account's provider. Every other
app sends transactional mail through the hub and never needs them."""

BULK_APPS = frozenset({"mail"})
"""Apps also sent the bulk sending figures: Campaign only."""

BULK = "bulk"
"""Kept beside the sections but not one of them: only Campaign is sent it, beside its sections."""

HUB_ROLES: list[dict[str, str]] = [
    {"id": "owner", "name": "Owner"},
    {"id": "admin", "name": "Admin"},
    {"id": "user", "name": "User"},
]


class SettingsError(ValueError):
    """A section that doesn't validate. `fields` maps dotted field paths to messages."""

    def __init__(self, message: str, fields: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.fields = fields or {}


# --------------------------------------------------------------------------- reading


def stored(conn: sqlite3.Connection, account_id: str) -> dict[str, sqlite3.Row]:
    rows = conn.execute("SELECT * FROM account_settings WHERE account_id = ?", (account_id,)).fetchall()
    return {r["section"]: r for r in rows if r["section"] in SECTIONS}


def section(conn: sqlite3.Connection, account_id: str, name: str) -> Any:
    """The section's model: what the account saved, or the empty defaults."""
    row = conn.execute(
        "SELECT value FROM account_settings WHERE account_id = ? AND section = ?", (account_id, name)
    ).fetchone()
    return validate(name, json.loads(row["value"])) if row else model_for(name)()


def values(conn: sqlite3.Connection, account_id: str) -> dict[str, dict[str, Any]]:
    """Every section the account has set, as JSON-ready dicts, secrets included."""
    return {
        name: validate(name, json.loads(row["value"])).model_dump(mode="json")
        for name, row in stored(conn, account_id).items()
    }


def version(conn: sqlite3.Connection, account_id: str) -> int:
    row = conn.execute("SELECT settings_version FROM accounts WHERE id = ?", (account_id,)).fetchone()
    return int(row["settings_version"]) if row else 0


def admin_areas(conn: sqlite3.Connection, account_id: str) -> dict[str, bool]:
    chosen = {
        r["section"]: bool(r["admins"])
        for r in conn.execute(
            "SELECT section, admins FROM settings_admin_areas WHERE account_id = ?", (account_id,)
        )
    }
    return {s: chosen.get(s, ADMINS_BY_DEFAULT[s]) for s in SECTIONS}


def can_edit(conn: sqlite3.Connection, person: Session, name: str) -> bool:
    """Owners always; admins where the owner allows it; nobody else (design §3.5)."""
    if person.role == "owner":
        return True
    return person.role == "admin" and admin_areas(conn, person.account_id).get(name, False)


def used_by(conn: sqlite3.Connection, account_id: str) -> dict[str, list[str]]:
    """{section: [app names]} for the account's apps that declared it."""
    found: dict[str, list[str]] = {s: [] for s in SECTIONS}
    for app in apps.account_apps(conn, account_id):
        for name in apps.manifest_of(app).uses_settings:
            if name in found:
                found[name].append(app["name"])
    return found


def role_apps(conn: sqlite3.Connection, account_id: str) -> list[dict[str, Any]]:
    """The hub's roles, then each app's, with their default names, for People > Role names."""
    listed: list[dict[str, Any]] = [{"slug": "_hub", "name": "StudioHub", "roles": HUB_ROLES}]
    for app in apps.account_apps(conn, account_id):
        manifest = apps.manifest_of(app)
        listed.append(
            {"slug": app["slug"], "name": app["name"], "roles": [r.model_dump() for r in manifest.roles]}
        )
    return listed


def role_name(conn: sqlite3.Connection, account_id: str, app: str, role: str, default: str) -> str:
    """What the account calls a role (design §3.7): its own name, or the default."""
    names: dict[str, str] = section(conn, account_id, "roles").names.get(app, {})
    return names.get(role, default)


# --------------------------------------------------------------------------- writing


def _errors(exc: ValidationError) -> dict[str, str]:
    found = {}
    for error in exc.errors():
        path = ".".join(str(p) for p in error["loc"])
        found[path or "_"] = str(error["msg"]).removeprefix("Value error, ")
    return found


def _keep_secrets(name: str, given: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """Secrets left blank keep what's stored: screens never get them back to send again."""
    merged: dict[str, Any] = json.loads(json.dumps(given))
    for path in SECRET_FIELDS.get(name, ()):
        *parents, leaf = path.split(".")
        node, old = merged, current
        for part in parents:
            node = node.setdefault(part, {})
            old = old.get(part, {}) if isinstance(old, dict) else {}
        if not node.get(leaf):
            node[leaf] = old.get(leaf, "") if isinstance(old, dict) else ""
    return merged


def _check_roles(conn: sqlite3.Connection, account_id: str, value: Any) -> None:
    known = {entry["slug"]: {r["id"] for r in entry["roles"]} for entry in role_apps(conn, account_id)}
    for app, names in value.names.items():
        if app not in known:
            raise SettingsError("That app isn't used here", {"names": f"No app called {app}"})
        for role in names:
            if role not in known[app]:
                raise SettingsError("That role doesn't exist", {"names": f"{app} has no role {role}"})


def save(conn: sqlite3.Connection, account_id: str, name: str, given: dict[str, Any], by: str | None) -> Any:
    """Validate and store a section, then tell the apps. Call inside a transaction."""
    if name not in SECTIONS:
        raise SettingsError(f"No settings section called {name}")
    current = section(conn, account_id, name).model_dump(mode="json")
    try:
        value = validate(name, _keep_secrets(name, given, current))
    except ValidationError as exc:
        raise SettingsError("Some details need fixing", _errors(exc)) from exc
    if isinstance(value, RoleNames):
        _check_roles(conn, account_id, value)
        # Names put back to the default aren't kept, so a later default change still shows.
        defaults = {e["slug"]: {r["id"]: r["name"] for r in e["roles"]} for e in role_apps(conn, account_id)}
        value.names = {
            app: kept
            for app, names in value.names.items()
            if (kept := {r: n for r, n in names.items() if n != defaults.get(app, {}).get(r)})
        }
    conn.execute(
        "INSERT INTO account_settings (account_id, section, value, updated_at, updated_by)"
        " VALUES (?, ?, ?, ?, ?) ON CONFLICT (account_id, section) DO UPDATE SET value = excluded.value,"
        " updated_at = excluded.updated_at, updated_by = excluded.updated_by",
        (account_id, name, value.model_dump_json(), now(), by),
    )
    changed(conn, account_id, [name])
    return value


def use_mail_server(
    conn: sqlite3.Connection,
    account_id: str,
    smtp: dict[str, Any],
    mail_from: str,
    reply_to: str | None,
    by: str | None,
) -> None:
    """Self-hosted: the server's mail is the only mail there is (decided 6 Dec). The apps, Campaign's
    bulk sending included, get the same server, and none keeps its own. Call inside a transaction."""
    value = section(conn, account_id, "sending").model_dump(mode="json")
    name, address = parseaddr(mail_from)
    value |= {"method": "smtp", "smtp": smtp, "from_name": name, "from_email": address}
    if reply_to is not None:
        value["reply_to"] = reply_to or None
    conn.execute("UPDATE account_apps SET own_sending = 0 WHERE account_id = ?", (account_id,))
    save(conn, account_id, "sending", value, by)


def bulk(conn: sqlite3.Connection, account_id: str) -> dict[str, Any]:
    """How Campaign's mail-outs leave, where that's different from other email: `from_email` empty
    for the usual address, `smtp` None for the usual mail server. Secrets included."""
    row = conn.execute(
        "SELECT value FROM account_settings WHERE account_id = ? AND section = ?", (account_id, BULK)
    ).fetchone()
    empty: dict[str, Any] = {"from_name": "", "from_email": "", "smtp": None}
    return empty | (json.loads(row["value"]) if row else {})


def save_bulk(conn: sqlite3.Connection, account_id: str, value: dict[str, Any], by: str | None) -> None:
    """Store it and tell Campaign. Call inside a transaction."""
    conn.execute(
        "INSERT INTO account_settings (account_id, section, value, updated_at, updated_by)"
        " VALUES (?, ?, ?, ?, ?) ON CONFLICT (account_id, section) DO UPDATE SET value = excluded.value,"
        " updated_at = excluded.updated_at, updated_by = excluded.updated_by",
        (account_id, BULK, json.dumps(value), now(), by),
    )
    changed(conn, account_id, ["sending"])


def set_admin_areas(conn: sqlite3.Connection, account_id: str, chosen: dict[str, bool]) -> dict[str, bool]:
    for name, allowed in chosen.items():
        if name not in SECTIONS:
            raise SettingsError(f"No settings section called {name}")
        conn.execute(
            "INSERT INTO settings_admin_areas (account_id, section, admins) VALUES (?, ?, ?)"
            " ON CONFLICT (account_id, section) DO UPDATE SET admins = excluded.admins",
            (account_id, name, int(allowed)),
        )
    return admin_areas(conn, account_id)


def changed(conn: sqlite3.Connection, account_id: str, sections: list[str]) -> None:
    """Bump the version and queue a push to every app of the account that uses these sections."""
    conn.execute("UPDATE accounts SET settings_version = settings_version + 1 WHERE id = ?", (account_id,))
    for app in apps.account_apps(conn, account_id):
        if set(apps.manifest_of(app).uses_settings) & set(sections):
            jobs.enqueue(conn, "settings", app["id"], account_id)


# --------------------------------------------------------------------------- what apps get


def mail_through_hub(conn: sqlite3.Connection, account_id: str, app_id: str) -> bool:
    row = conn.execute(
        "SELECT own_sending FROM account_apps WHERE account_id = ? AND app_id = ?", (account_id, app_id)
    ).fetchone()
    return not (row and row["own_sending"])


def document(conn: sqlite3.Connection, account_id: str, app: sqlite3.Row) -> dict[str, Any]:
    """What `PUT /_studio/accounts/{a}/settings` carries for this app: the sections it declared
    that the account has set, with the version. Role names only for this app; sending's
    secrets, and how bulk email is sent, only for Campaign."""
    declared = set(apps.manifest_of(app).uses_settings)
    sent: dict[str, Any] = {}
    for name, value in values(conn, account_id).items():
        if name not in declared:
            continue
        if name == "sending" and app["slug"] not in SENDING_SECRET_APPS:
            value = public_view(name, validate(name, value))
        if name == "roles":
            value = {"names": {app["slug"]: value.get("names", {}).get(app["slug"], {})}}
        sent[name] = value
    extra = {BULK: bulk(conn, account_id)} if app["slug"] in BULK_APPS else {}
    return {
        **extra,
        "version": version(conn, account_id),
        "settings": sent,
        "mail_through_hub": mail_through_hub(conn, account_id, app["id"]),
        "change_url": "/business",
    }


def app_joined(conn: sqlite3.Connection, account_id: str, app_id: str) -> None:
    """An app that uses shared settings was turned on (or now declares them): ask for its own
    values first (§5.4), then send the hub's. The push waits for the question to be answered."""
    app = conn.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
    if app is None or not apps.manifest_of(app).uses_settings:
        return
    jobs.enqueue(conn, "settings_offer", app_id, account_id)
    jobs.enqueue(conn, "settings", app_id, account_id)


# --------------------------------------------------------------------------- joining (§5.4)


def _flat(value: Any, prefix: str = "") -> dict[str, Any]:
    """{"address.city": "Perth", ...}: leaves only, lists kept whole."""
    if not isinstance(value, dict):
        return {prefix: value}
    out: dict[str, Any] = {}
    for key, item in value.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        out.update(_flat(item, path) if isinstance(item, dict) and key != "names" else {path: item})
    return out


def _set(target: dict[str, Any], path: str, item: Any) -> None:
    *parents, leaf = path.split(".")
    node = target
    for part in parents:
        node = node.setdefault(part, {})
    node[leaf] = item


def _blank(item: Any) -> bool:
    return item in (None, "", [], {}, False) or item == "0"


def record_offer(conn: sqlite3.Connection, account_id: str, app_id: str, offered: dict[str, Any]) -> bool:
    """Keep an app's values if there's anything in them worth offering. Returns whether one was kept."""
    app = conn.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
    declared = set(apps.manifest_of(app).uses_settings) if app else set()
    clean: dict[str, Any] = {}
    for name, value in offered.items():
        if name not in declared or name not in SECTIONS or not isinstance(value, dict):
            continue
        try:
            model = validate(name, value)
        except ValidationError:
            continue  # an app's half-filled section isn't worth offering
        if any(not _blank(v) for v in _flat(model.model_dump(mode="json")).values()):
            clean[name] = model.model_dump(mode="json")
    if not clean or not _differences(conn, account_id, clean):
        return False
    conn.execute(
        "UPDATE settings_offers SET status = 'dismissed', decided_at = ? WHERE account_id = ? AND app_id = ?"
        " AND status = 'open'",
        (now(), account_id, app_id),
    )
    conn.execute(
        "INSERT INTO settings_offers (id, account_id, app_id, value, received_at) VALUES (?, ?, ?, ?, ?)",
        (new_id("offer"), account_id, app_id, json.dumps(clean), now()),
    )
    return True


def _differences(conn: sqlite3.Connection, account_id: str, offered: dict[str, Any]) -> list[dict[str, Any]]:
    """Per section: empty in the hub (offer the lot) or the fields that differ."""
    have = stored(conn, account_id)
    found = []
    for name, value in offered.items():
        if name == "sending":
            continue  # email is set up in one place: Settings > Email
        secrets = set(SECRET_FIELDS.get(name, ()))
        theirs = _flat(value)
        if name not in have:
            fields = [
                {"path": p, "app": "(saved)" if p in secrets else v, "hub": None}
                for p, v in theirs.items()
                if not _blank(v)
            ]
            if fields:
                found.append(_offered(name, True, fields))
            continue
        ours = _flat(validate(name, json.loads(have[name]["value"])).model_dump(mode="json"))
        fields = [
            {
                "path": p,
                "app": "(saved)" if p in secrets else v,
                "hub": ("(saved)" if ours.get(p) else "") if p in secrets else ours.get(p),
            }
            for p, v in theirs.items()
            if not _blank(v) and v != ours.get(p)
        ]
        if fields:
            found.append(_offered(name, False, fields))
    return found


def _offered(name: str, hub_empty: bool, fields: list[dict[str, Any]]) -> dict[str, Any]:
    return {"section": name, "label": SECTION_NAMES[name], "hub_empty": hub_empty, "fields": fields}


def open_offers(conn: sqlite3.Connection, account_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT o.*, a.name AS app_name, a.slug FROM settings_offers o JOIN apps a ON a.id = o.app_id"
        " WHERE o.account_id = ? AND o.status = 'open' ORDER BY o.received_at",
        (account_id,),
    ).fetchall()
    listed = []
    for row in rows:
        sections = _differences(conn, account_id, json.loads(row["value"]))
        if sections:
            listed.append(
                {
                    "id": row["id"],
                    "app": {"slug": row["slug"], "name": row["app_name"]},
                    "received_at": row["received_at"],
                    "sections": sections,
                }
            )
    return listed


def use_offer(
    conn: sqlite3.Connection, account_id: str, offer_id: str, chosen: list[str], person: Session
) -> list[str]:
    """Take the chosen fields ("profile.business_name", ...) from the app's values; everything
    else stays as the hub has it. Returns the sections changed. Call inside a transaction."""
    row = conn.execute(
        "SELECT * FROM settings_offers WHERE id = ? AND account_id = ? AND status = 'open'",
        (offer_id, account_id),
    ).fetchone()
    if row is None:
        raise SettingsError("That offer has already been dealt with")
    offered: dict[str, Any] = json.loads(row["value"])
    by_section: dict[str, list[str]] = {}
    for item in chosen:
        name, _, path = item.partition(".")
        if name not in offered or not path or path not in _flat(offered[name]):
            raise SettingsError(f"{item} isn't in what the app offered")
        by_section.setdefault(name, []).append(path)
    changed_sections = []
    for name, paths in by_section.items():
        if not can_edit(conn, person, name):
            raise SettingsError(f"Only owners can change {SECTION_NAMES[name]}")
        merged = section(conn, account_id, name).model_dump(mode="json")
        theirs = _flat(offered[name])
        for path in paths:
            _set(merged, path, theirs[path])
        save(conn, account_id, name, merged, person.user_id)
        changed_sections.append(name)
    conn.execute(
        "UPDATE settings_offers SET status = 'used', decided_at = ?, decided_by = ? WHERE id = ?",
        (now(), person.user_id, offer_id),
    )
    return changed_sections


def dismiss_offer(conn: sqlite3.Connection, account_id: str, offer_id: str, person: Session) -> bool:
    return bool(
        conn.execute(
            "UPDATE settings_offers SET status = 'dismissed', decided_at = ?, decided_by = ?"
            " WHERE id = ? AND account_id = ? AND status = 'open'",
            (now(), person.user_id, offer_id, account_id),
        ).rowcount
    )
