"""Studio apps known to this install: manifests, which accounts use them, and grants.

An app describes itself in a manifest (served at /_studio/manifest and baked into its
image). The hub never hard-codes an app's roles: the role dropdowns come from here.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .db import now
from .ids import new_id

# Paths the hub's own web app uses; an app can't be served at one of these.
HUB_PATHS = frozenset(
    {
        "_hub", "_studio", "account", "invite", "reset", "forgot", "recover", "me", "well-known",
        # The hub's sections from 0.2 on (design §3.3)
        "people", "apps", "backups", "server", "history", "business", "automations", "teams", "help",
        "no-access", "signup", "settings",
    }
)  # fmt: skip
_SLUG = re.compile(r"^[a-z][a-z0-9-]{1,30}$")


class Role(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,30}$")]
    name: Annotated[str, Field(min_length=1, max_length=60)]


class _Declared(BaseModel):
    """Part of a contract 2 manifest. Unknown keys are ignored, so newer apps still register."""

    model_config = ConfigDict(extra="ignore")


class EventDecl(_Declared):
    """An event the app reports (design §4.1, §4.3)."""

    type: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]*$", max_length=60)]
    summary: Annotated[str, Field(max_length=200)] = ""
    """For the activity feed, with {placeholders} from the event's data."""
    feed: bool = False
    roles: list[str] | None = None
    """Only people with one of these app roles see it in activity; None: everyone with access."""
    example: dict[str, Any] = Field(default_factory=dict)


class ActionDecl(_Declared):
    """Something the hub may ask the app to do, for automations (design §6)."""

    id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]*$", max_length=60)]
    name: Annotated[str, Field(min_length=1, max_length=100)]
    input: dict[str, Any] | str = Field(default_factory=dict)
    """A JSON Schema, or the app-relative address of one."""
    returns: list[str] = Field(default_factory=list)
    roles: list[str] | None = None
    """App roles that may use it in an automation (design §6.3); None: anyone with access."""


AppSlug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]*$", max_length=40)]


class AnswerDecl(_Declared):
    """A question other apps may ask this one straight away, through the hub (`ask`): Bookings
    asking Members to hold a class from someone's pack, say."""

    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]*$", max_length=60)]
    callers: Annotated[
        list[Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]*$", max_length=40)]], Field(max_length=20)
    ]
    """The apps that may ask it, by slug."""
    summary: Annotated[str, Field(max_length=200)] = ""


class AddressDecl(_Declared):
    """Public pages of the app that a business may put on a host name of its own (README "App
    addresses"): Members' member area on members.swanriveryoga.com, say. The host's `/` is the
    app's `root`; `paths` are other public paths of the app served there under their own names
    (its `/static/` at the host's `/static/`). Each must be one of the app's `public_paths`."""

    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]*$", max_length=40)]
    summary: Annotated[str, Field(max_length=200)] = ""
    root: Annotated[str, Field(pattern=r"^/[a-z0-9_./-]*/$", max_length=100)]
    paths: Annotated[
        list[Annotated[str, Field(pattern=r"^/[a-z0-9_./-]+/$", max_length=100)]], Field(max_length=10)
    ] = []


class StatDecl(_Declared):
    """A figure the home screen can show (design §7.1)."""

    id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]*$", max_length=60)]
    label: Annotated[str, Field(min_length=1, max_length=60)]
    format: str = "number"
    link: str | None = None
    roles: list[str] | None = None


class DemoDecl(BaseModel):
    """The app loads the Demo module's sample business (README "Demo accounts"): it answers
    `GET` and `POST /_studio/accounts/{account}/demo[/load]` for documents of this format."""

    model_config = ConfigDict(extra="allow")
    format: Annotated[int, Field(ge=1, le=1000)]


SETTINGS_SECTIONS = ("profile", "branding", "regional", "tax", "sending", "website", "roles")


class Manifest(BaseModel):
    """What an app tells the hub about itself. Unknown keys are kept but ignored, so a
    newer app still registers with an older hub."""

    model_config = ConfigDict(extra="allow")
    slug: str
    name: Annotated[str, Field(min_length=1, max_length=60)]
    version: Annotated[str, Field(max_length=40)] = ""
    contract: int = 1
    roles: Annotated[list[Role], Field(min_length=1)]
    default_role: str
    icon: str | None = None
    port: int = 8080
    public_paths: Annotated[list[str], Field(default_factory=list, max_length=50)]
    """Paths under the app that work without signing in, such as unsubscribe links and
    webhooks: prefixes relative to the app, like "/u/" or "/webhooks/"."""

    api_paths: Annotated[list[str], Field(default_factory=list, max_length=20)]
    """Paths under the app that scripts may call with the app's own API keys (an
    `Authorization` header) instead of a StudioHub sign-in, like "/api/v1/"."""

    # Contract 2 (StudioHub-Functional-Design.md §4.1). All optional: contract 1 apps leave them out.
    uses_settings: Annotated[list[str], Field(default_factory=list, max_length=20)]
    events: Annotated[list[EventDecl], Field(default_factory=list, max_length=200)]
    actions: Annotated[list[ActionDecl], Field(default_factory=list, max_length=200)]
    stats: Annotated[list[StatDecl], Field(default_factory=list, max_length=50)]
    answers: Annotated[list[AnswerDecl], Field(default_factory=list, max_length=100)]
    """Questions other apps may ask it through the hub (`ask`)."""
    addresses: Annotated[list[AddressDecl], Field(default_factory=list, max_length=5)]
    """Public pages the business may put on a host name of its own (README "App addresses")."""
    search: bool = False
    attention: bool = False
    invite_options: bool = False
    """The app asks for more in the Add someone box (Inbox: the mailbox address): it answers
    `GET /_studio/accounts/{a}/invite-options` and `POST …/invite-options/check` (invite_options.py)."""
    customer_paths: Annotated[list[str], Field(default_factory=list, max_length=50)]
    """Paths under the app for the business's customers (members, people booking), not staff."""

    links: bool = False
    """The app has links of its own that can do a hub recipe's job (recipes.py): it answers
    `GET /_studio/accounts/{account}/links` and `POST …/links/{id}`."""

    demo: DemoDecl | None = None
    """Set when the app can load the sample business (README "Demo accounts")."""
    demo_module: bool = False
    """The Demo module itself: it may ask the hub to load the sample business into an account."""

    @field_validator("uses_settings")
    @classmethod
    def _sections(cls, value: list[str]) -> list[str]:
        # Sections a newer hub knows are kept; this hub just won't send them.
        return [v for v in value if isinstance(v, str) and len(v) <= 40]

    @field_validator("public_paths", "api_paths", "customer_paths")
    @classmethod
    def _public_paths(cls, value: list[str]) -> list[str]:
        for path in value:
            if not path.startswith("/") or ".." in path or "//" in path or len(path) > 100:
                raise ValueError(f"public path {path!r} must start with / and stay inside the app")
        return value

    @field_validator("slug")
    @classmethod
    def _slug(cls, value: str) -> str:
        if not _SLUG.match(value) or value in HUB_PATHS:
            raise ValueError("must be 2 to 31 lowercase letters, numbers or hyphens, and not a hub path")
        return value

    @model_validator(mode="after")
    def _default_role(self) -> Manifest:
        if self.default_role not in {r.id for r in self.roles}:
            raise ValueError("default_role must be one of the roles")
        return self

    @model_validator(mode="after")
    def _addresses(self) -> Manifest:
        # Only public pages go on an address: it's served outside the hub's sign-in check.
        for address in self.addresses:
            for path in (address.root, *address.paths):
                if ".." in path or "//" in path or not any(path.startswith(p) for p in self.public_paths):
                    raise ValueError(f"address {address.name}: {path} isn't one of the app's public paths")
        if len({a.name for a in self.addresses}) != len(self.addresses):
            raise ValueError("each address needs a name of its own")
        return self

    def role_ids(self) -> list[str]:
        return [r.id for r in self.roles]


def manifest_of(row: sqlite3.Row) -> Manifest:
    return Manifest.model_validate(json.loads(row["manifest"]))


def register(conn: sqlite3.Connection, manifest: Manifest, upstream: str) -> str:
    """Add an app, or update it when its slug is already known. Returns its ID."""
    existing = conn.execute("SELECT id, manifest FROM apps WHERE slug = ?", (manifest.slug,)).fetchone()
    data = manifest.model_dump_json()
    if existing:
        existing_manifest = Manifest.model_validate(json.loads(existing["manifest"]))
        conn.execute(
            "UPDATE apps SET name = ?, version = ?, manifest = ?, upstream = ? WHERE id = ?",
            (manifest.name, manifest.version, data, upstream, existing["id"]),
        )
        app_id: str = existing["id"]
        # A role the new version dropped falls back to its default role, so nobody silently loses access.
        roles = manifest.role_ids()
        marks = ",".join("?" * len(roles))
        conn.execute(
            f"UPDATE grants SET role = ? WHERE app_id = ? AND role NOT IN ({marks})",
            (manifest.default_role, app_id, *roles),
        )
        conn.execute(
            f"UPDATE grants SET direct_role = ? WHERE app_id = ? AND direct_role NOT IN ({marks})",
            (manifest.default_role, app_id, *roles),
        )
        conn.execute(
            f"UPDATE team_grants SET role = ? WHERE app_id = ? AND role NOT IN ({marks})",
            (manifest.default_role, app_id, *roles),
        )
        if manifest.uses_settings and not existing_manifest.uses_settings:
            # Updated to a version that uses the shared settings: treat it as joining (design §5.4).
            from . import business

            for row in conn.execute("SELECT account_id FROM account_apps WHERE app_id = ?", (app_id,)):
                business.app_joined(conn, row["account_id"], app_id)
        elif set(manifest.uses_settings) - set(existing_manifest.uses_settings):
            # It now uses more sections (Inbox and branding): send them, without asking again.
            from . import jobs

            for row in conn.execute("SELECT account_id FROM account_apps WHERE app_id = ?", (app_id,)):
                jobs.enqueue(conn, "settings", app_id, row["account_id"])
        return app_id
    app_id = new_id("app")
    conn.execute(
        "INSERT INTO apps (id, slug, name, version, manifest, upstream, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (app_id, manifest.slug, manifest.name, manifest.version, data, upstream, now()),
    )
    return app_id


def enable(conn: sqlite3.Connection, account_id: str, app_id: str) -> None:
    """Turn an app on for an account, and ask the app to set up the account's folder."""
    from . import jobs

    added = conn.execute(
        "INSERT OR IGNORE INTO account_apps (account_id, app_id, enabled_at) VALUES (?, ?, ?)",
        (account_id, app_id, now()),
    ).rowcount
    if added:
        jobs.enqueue(conn, "provision", app_id, account_id)
        jobs.enqueue(conn, "import_local", app_id, account_id)  # any logins the app kept itself
        from . import business

        business.app_joined(conn, account_id, app_id)


def new_credential(conn: sqlite3.Connection, app_id: str, credential: str | None = None) -> str:
    """A fresh credential for the app install to call the hub's API with. Shown once."""
    import hashlib
    import secrets

    credential = credential or "shc_" + secrets.token_urlsafe(32)
    conn.execute(
        "UPDATE apps SET credential_hash = ? WHERE id = ?",
        (hashlib.sha256(credential.encode()).hexdigest(), app_id),
    )
    return credential


def account_apps(conn: sqlite3.Connection, account_id: str) -> list[sqlite3.Row]:
    """Installed apps this account uses, by name."""
    rows: list[sqlite3.Row] = conn.execute(
        "SELECT a.* FROM apps a JOIN account_apps aa ON aa.app_id = a.id"
        " WHERE aa.account_id = ? AND a.status = 'installed' ORDER BY a.name",
        (account_id,),
    ).fetchall()
    return rows


def app_by_slug(conn: sqlite3.Connection, account_id: str, slug: str) -> sqlite3.Row | None:
    """An installed app this account uses, or None."""
    row: sqlite3.Row | None = conn.execute(
        "SELECT a.* FROM apps a JOIN account_apps aa ON aa.app_id = a.id"
        " WHERE aa.account_id = ? AND a.slug = ? AND a.status = 'installed'",
        (account_id, slug),
    ).fetchone()
    return row


def public_app(row: sqlite3.Row) -> dict[str, Any]:
    manifest = manifest_of(row)
    return {
        "id": row["id"],
        "slug": row["slug"],
        "name": row["name"],
        "version": row["version"],
        "path": f"/{row['slug']}/",
        "icon": manifest.icon,
        "roles": [r.model_dump() for r in manifest.roles],
        "default_role": manifest.default_role,
        "invite_options": manifest.invite_options,
        "contract": manifest.contract,
        "declares": {
            "uses_settings": manifest.uses_settings,
            "events": [e.model_dump() for e in manifest.events],
            "actions": [a.model_dump() for a in manifest.actions],
            "stats": [st.model_dump() for st in manifest.stats],
            "search": manifest.search,
            "attention": manifest.attention,
            "customer_paths": manifest.customer_paths,
        },
    }


# ---------------------------------------------------------------------------
# Grants


def grants_for_user(conn: sqlite3.Connection, user_id: str) -> dict[str, str]:
    """{app slug: role} for every installed app the user may open."""
    rows = conn.execute(
        "SELECT a.slug, g.role FROM grants g JOIN apps a ON a.id = g.app_id"
        " JOIN users u ON u.id = g.user_id"
        " JOIN account_apps aa ON aa.app_id = a.id AND aa.account_id = u.account_id"
        " WHERE g.user_id = ? AND a.status = 'installed'",
        (user_id,),
    ).fetchall()
    return {r["slug"]: r["role"] for r in rows}


def set_grant(conn: sqlite3.Connection, user_id: str, app: sqlite3.Row, role: str) -> None:
    """Give the person this role directly. Their effective role is the higher of it and any
    team's (F8)."""
    if role not in manifest_of(app).role_ids():
        raise ValueError(f"{app['name']} has no role {role!r}")
    conn.execute(
        "INSERT INTO grants (user_id, app_id, role, direct_role, created_at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (user_id, app_id) DO UPDATE SET direct_role = excluded.direct_role",
        (user_id, app["id"], role, role, now()),
    )
    recompute(conn, user_id, app)


def remove_grant(conn: sqlite3.Connection, user_id: str, app_id: str) -> None:
    """Take away the role given directly. A team can still give the app (F8)."""
    conn.execute("UPDATE grants SET direct_role = NULL WHERE user_id = ? AND app_id = ?", (user_id, app_id))
    app = conn.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
    if app is None:
        conn.execute("DELETE FROM grants WHERE user_id = ? AND app_id = ?", (user_id, app_id))
        return
    recompute(conn, user_id, app)


def highest(app: sqlite3.Row, roles: list[str]) -> str | None:
    """The highest of these roles, by the order the app's manifest lists them (first is highest)."""
    order = manifest_of(app).role_ids()
    known = [r for r in roles if r in order]
    return min(known, key=order.index) if known else None


def recompute(conn: sqlite3.Connection, user_id: str, app: sqlite3.Row) -> str | None:
    """Set the person's effective role in the app from their direct role and their teams'.
    Returns it, or None when they no longer have the app."""
    row = conn.execute(
        "SELECT direct_role FROM grants WHERE user_id = ? AND app_id = ?", (user_id, app["id"])
    ).fetchone()
    roles = [row["direct_role"]] if row is not None and row["direct_role"] else []
    roles += [
        r["role"]
        for r in conn.execute(
            "SELECT tg.role FROM team_grants tg JOIN team_members tm ON tm.team_id = tg.team_id"
            " WHERE tm.user_id = ? AND tg.app_id = ?",
            (user_id, app["id"]),
        )
    ]
    effective = highest(app, roles)
    if effective is None:
        conn.execute("DELETE FROM grants WHERE user_id = ? AND app_id = ?", (user_id, app["id"]))
    elif row is None:
        conn.execute(
            "INSERT INTO grants (user_id, app_id, role, direct_role, created_at) VALUES (?, ?, ?, NULL, ?)",
            (user_id, app["id"], effective, now()),
        )
    else:
        conn.execute(
            "UPDATE grants SET role = ? WHERE user_id = ? AND app_id = ?", (effective, user_id, app["id"])
        )
    return effective


def role_sources(conn: sqlite3.Connection, user_id: str) -> dict[str, list[dict[str, Any]]]:
    """{app slug: where each of the person's roles comes from}: directly, or from a team."""
    out: dict[str, list[dict[str, Any]]] = {}
    for r in conn.execute(
        "SELECT a.slug, g.direct_role FROM grants g JOIN apps a ON a.id = g.app_id"
        " WHERE g.user_id = ? AND g.direct_role IS NOT NULL",
        (user_id,),
    ):
        out.setdefault(r["slug"], []).append({"role": r["direct_role"], "from": "direct"})
    for r in conn.execute(
        "SELECT a.slug, tg.role, t.id, t.name FROM team_grants tg"
        " JOIN team_members tm ON tm.team_id = tg.team_id JOIN teams t ON t.id = tg.team_id"
        " JOIN apps a ON a.id = tg.app_id WHERE tm.user_id = ? ORDER BY t.name",
        (user_id,),
    ):
        out.setdefault(r["slug"], []).append(
            {"role": r["role"], "from": "team", "team": {"id": r["id"], "name": r["name"]}}
        )
    return out
