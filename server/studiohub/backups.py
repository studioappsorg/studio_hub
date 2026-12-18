"""Backups, restores, exports and deleting accounts.

An account's data is its folder, `<data>/<account>/`, one subfolder per app. A backup copies
every SQLite database in it with SQLite's online backup API, so each copy is consistent even
while apps are writing, and copies other files (uploaded images) as they are. Backups live in
`_hub/backups/<account>/<time>/`; an optional command copies each one off the server.

An export is a zip of the account's data plus its people, their roles and app access, which
`studiohub import-account` (or the hub of another install) turns back into the same account.
"""

from __future__ import annotations

import io
import json
import logging
import shlex
import shutil
import sqlite3
import subprocess
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import accounts, apps, business, jobs, teams, usernames, walls
from .config import Settings
from .db import now, transaction
from .ids import new_id

log = logging.getLogger("studiohub")
EXPORT_FORMAT = "studiohub-account"


def _is_sqlite(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(16) == b"SQLite format 3\x00"


def _snapshot(source: Path, target: Path, skip: tuple[str, ...] = ()) -> int:
    """Copy an account folder: databases through the backup API, other files as they are.
    SQLite's -wal and -shm files are skipped: the backup API already includes their contents.
    `skip`: top-level names inside `source` to leave out."""
    total = 0
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if relative.parts and relative.parts[0] in skip:
            continue
        # Links are left out: the hub is root, so an app's link to another app's file (or the hub's
        # own keys) would otherwise be copied into a backup its account's owner can download.
        if path.is_symlink() or not path.is_file() or path.name.endswith(("-wal", "-shm", "-journal")):
            continue
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if _is_sqlite(path):
            src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            dst = sqlite3.connect(destination)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
        else:
            shutil.copy2(path, destination)
        total += destination.stat().st_size
    return total


def account_dir(settings: Settings, account: sqlite3.Row) -> Path:
    return settings.data_dir / str(account["username"])


def _unlink_links(folder: Path, path: Path) -> None:
    """Before the hub, which is root, writes `path` inside an app's `folder`: an app could have put
    a link there, to have the hub write somewhere else for it."""
    for part in (path, *path.parents):
        if part == folder:
            return
        if part.is_symlink():
            part.unlink()


def backup(settings: Settings, conn: sqlite3.Connection, account: sqlite3.Row, kind: str) -> dict[str, Any]:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    relative = f"{account['username']}/{stamp}-{kind}"
    target = settings.backup_dir / relative
    source = account_dir(settings, account)
    target.mkdir(parents=True, exist_ok=True)
    size = _snapshot(source, target) if source.is_dir() else 0
    offsite = _offsite(settings, target, account["username"])
    backup_id = new_id("backup")
    with transaction(conn):
        conn.execute(
            "INSERT INTO backups (id, account_id, kind, path, bytes, offsite, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (backup_id, account["id"], kind, relative, size, offsite, now()),
        )
    prune(settings, conn, account)
    return {"id": backup_id, "path": relative, "bytes": size, "offsite": offsite}


SERVER = "_server"
"""backups/_server/: the server's own backups, beside each account's."""


def offsite_command(template: str, target: Path, account: str) -> str:
    """The off-site command for one backup: {path} is its folder, {account} whose it is, and
    {name} the folder's own name (so each backup lands in a folder of its own)."""
    return (
        template.replace("{path}", shlex.quote(str(target)))
        .replace("{account}", shlex.quote(account))
        .replace("{name}", shlex.quote(target.name))
    )


def _offsite(settings: Settings, target: Path, name: str) -> str:
    """Copies the backup off the server, encrypted (sealed.py): the command is given a folder
    holding one file, `<backup>.tar.gz.age`, never the backup itself."""
    if not settings.backup_command:
        return ""
    from . import sealed

    folder = sealed.staging(settings, target.name)
    try:
        try:
            sealed.seal(settings, target, folder)
        except (OSError, sealed.SealedError, ValueError) as exc:
            log.warning("Couldn't encrypt %s for its off-site copy: %s", target, exc)
            return f"failed: couldn't encrypt it ({exc})"[:300]
        command = offsite_command(settings.backup_command, folder, name)
        result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=3600)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    offsite = "copied" if result.returncode == 0 else f"failed: {(result.stderr or result.stdout)[-300:]}"
    if result.returncode:
        log.warning("Off-site copy of %s failed: %s", target, offsite)
    return offsite


def server_backup(settings: Settings, conn: sqlite3.Connection, kind: str = "scheduled") -> dict[str, Any]:
    """Back up what no account owns (design §8.3): the apps' install-wide folders in `_apps/`
    (Campaign's people and API keys, Ledger's list of logins) and StudioHub's own `_hub/`
    (hub.db, signing keys), without the backups folder itself."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    relative = f"{SERVER}/{stamp}-{kind}"
    target = settings.backup_dir / relative
    target.mkdir(parents=True, exist_ok=True)
    size = 0
    apps_dir = settings.data_dir / "_apps"
    if apps_dir.is_dir():
        size += _snapshot(apps_dir, target / "_apps")
    # The backup keys stay out: an off-site copy must never carry what opens it (sealed.py).
    from .sealed import KEYS as sealed_keys

    own = (settings.backup_dir, settings.outbox_dir, settings.hub_dir / "tmp")
    skip = (*(p.name for p in own), sealed_keys)
    size += _snapshot(settings.hub_dir, target / "_hub", skip=skip)
    offsite = _offsite(settings, target, SERVER)
    backup_id = new_id("backup")
    with transaction(conn):
        conn.execute(
            "INSERT INTO server_backups (id, kind, path, bytes, offsite, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (backup_id, kind, relative, size, offsite, now()),
        )
    old = conn.execute(
        "SELECT id, path FROM server_backups WHERE kind = 'scheduled'"
        " ORDER BY created_at DESC LIMIT -1 OFFSET ?",
        (settings.backup_keep,),
    ).fetchall()
    for row in old:
        shutil.rmtree(settings.backup_dir / row["path"], ignore_errors=True)
        with transaction(conn):
            conn.execute("DELETE FROM server_backups WHERE id = ?", (row["id"],))
    return {"id": backup_id, "path": relative, "bytes": size, "offsite": offsite}


def server_backup_due(settings: Settings, conn: sqlite3.Connection) -> bool:
    if settings.backup_every_hours <= 0:
        return False
    since = (
        (datetime.now(UTC) - timedelta(hours=settings.backup_every_hours)).isoformat().replace("+00:00", "Z")
    )
    return not conn.execute(
        "SELECT 1 FROM server_backups WHERE kind = 'scheduled' AND created_at > ?", (since,)
    ).fetchone()


def prune(settings: Settings, conn: sqlite3.Connection, account: sqlite3.Row) -> None:
    """Keep the newest `backup_keep` scheduled backups, and every manual one."""
    old = conn.execute(
        "SELECT id, path FROM backups WHERE account_id = ? AND kind = 'scheduled'"
        " ORDER BY created_at DESC LIMIT -1 OFFSET ?",
        (account["id"], settings.backup_keep),
    ).fetchall()
    for row in old:
        shutil.rmtree(settings.backup_dir / row["path"], ignore_errors=True)
        with transaction(conn):
            conn.execute("DELETE FROM backups WHERE id = ?", (row["id"],))


def due_for_backup(settings: Settings, conn: sqlite3.Connection) -> list[sqlite3.Row]:
    if settings.backup_every_hours <= 0:
        return []
    since = (
        (datetime.now(UTC) - timedelta(hours=settings.backup_every_hours)).isoformat().replace("+00:00", "Z")
    )
    rows: list[sqlite3.Row] = conn.execute(
        "SELECT * FROM accounts a WHERE a.status = 'active' AND NOT EXISTS ("
        " SELECT 1 FROM backups b WHERE b.account_id = a.id AND b.kind = 'scheduled' AND b.created_at > ?)",
        (since,),
    ).fetchall()
    return rows


def restore(settings: Settings, conn: sqlite3.Connection, account: sqlite3.Row, backup_id: str) -> None:
    """Put an account's data back as it was in a backup. Only this account is touched.

    The account is closed while the files go back (its addresses answer "not found" for those
    seconds), a backup of the current state is made first so a restore can itself be undone,
    and apps are asked to resync their people afterwards: the hub's people aren't restored."""
    row = conn.execute(
        "SELECT * FROM backups WHERE id = ? AND account_id = ?", (backup_id, account["id"])
    ).fetchone()
    if row is None:
        raise LookupError(backup_id)
    with transaction(conn):
        conn.execute("UPDATE accounts SET status = 'suspended' WHERE id = ?", (account["id"],))
    try:
        backup(settings, conn, account, "before-restore")
        source = settings.backup_dir / row["path"]
        target = account_dir(settings, account)
        for path in sorted(source.rglob("*")):
            if path.is_dir():
                continue
            destination = target / path.relative_to(source)
            _unlink_links(target, destination)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if _is_sqlite(path) and destination.exists():
                # Through the backup API, so apps holding the database open see the restored copy.
                src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
                dst = sqlite3.connect(destination, timeout=30)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
                    src.close()
            else:
                shutil.copy2(path, destination)
        walls.settle(settings, conn, str(account["username"]))  # copied as the hub; the apps must own them
    finally:
        with transaction(conn):
            conn.execute("UPDATE accounts SET status = 'active' WHERE id = ?", (account["id"],))
            for app_id in jobs.app_ids_for_account(conn, account["id"]):
                jobs.enqueue(conn, "sync", app_id, account["id"])


# ---------------------------------------------------------------------------
# Export and import


def export(settings: Settings, conn: sqlite3.Connection, account: sqlite3.Row) -> bytes:
    """The account as one zip: account.json (its people, roles and app access; passwords as
    their hashes, so everyone can sign in where it's imported) and a snapshot of data/."""
    people = conn.execute(
        "SELECT u.id, u.email, u.name, u.password_hash, u.status, u.created_at, r.role"
        " FROM users u JOIN account_roles r ON r.user_id = u.id WHERE u.account_id = ? ORDER BY u.created_at",
        (account["id"],),
    ).fetchall()
    manifest = {
        "format": EXPORT_FORMAT,
        "version": 1,
        "exported_at": now(),
        "account": {k: account[k] for k in ("username", "display_name", "plan", "created_at")},
        "apps": [r["slug"] for r in apps.account_apps(conn, account["id"])],
        "settings": business.values(conn, account["id"]),
        "users": [
            {**{k: p[k] for k in ("id", "email", "name", "password_hash", "status", "created_at", "role")},
             "grants": _direct_grants(conn, p["id"])}
            for p in people
        ],
        "teams": [
            {"name": t["name"], "description": t["description"], "people": [x["email"] for x in t["people"]],
             "apps": {a["slug"]: a["role"] for a in t["apps"]}}
            for t in teams.listing(conn, account["id"])
        ],
    }  # fmt: skip
    staging = settings.hub_dir / "tmp" / f"export-{new_id('backup')}"
    try:
        _snapshot(account_dir(settings, account), staging) if account_dir(
            settings, account
        ).is_dir() else None
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("account.json", json.dumps(manifest, indent=2))
            for path in sorted(staging.rglob("*")) if staging.exists() else []:
                if path.is_file():
                    archive.write(path, f"data/{path.relative_to(staging).as_posix()}")
        return buffer.getvalue()
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def import_account(
    settings: Settings, conn: sqlite3.Connection, archive: bytes, *, username: str | None = None
) -> str:
    """Create an account from an export. Returns its username. Refuses to overwrite anything."""
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        manifest = json.loads(zipped.read("account.json"))
        if manifest.get("format") != EXPORT_FORMAT:
            raise ValueError("That isn't a StudioHub account export.")
        name = (username or manifest["account"]["username"]).lower()
        problem = usernames.problem(name)
        if problem:
            raise ValueError(problem)
        target = settings.data_dir / name
        if conn.execute("SELECT 1 FROM accounts WHERE username = ?", (name,)).fetchone():
            raise ValueError(f"There's already an account called {name}.")
        if target.exists() and any(target.iterdir()):
            raise ValueError(f"{target} already has data in it.")
        for member in zipped.namelist():
            if not member.startswith("data/") or member.endswith("/"):
                continue
            relative = Path(member[len("data/") :])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError(f"Unsafe path in the export: {member}")
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(zipped.read(member))
    if target.exists():
        walls.settle(settings, conn, name)
    with transaction(conn):
        account_id = accounts.create_account(
            conn,
            username=name,
            display_name=manifest["account"]["display_name"],
            plan=manifest["account"]["plan"],
        )
        installed = {r["slug"]: r for r in conn.execute("SELECT * FROM apps WHERE status = 'installed'")}
        for person in manifest["users"]:
            user_id = accounts.create_user(
                conn, account_id=account_id, email=person["email"], name=person["name"], role=person["role"],
                password=None,
            )  # fmt: skip
            conn.execute(
                "UPDATE users SET password_hash = ?, status = ? WHERE id = ?",
                (person["password_hash"], person["status"], user_id),
            )
            for slug, role in person["grants"].items():
                if slug in installed and role in apps.manifest_of(installed[slug]).role_ids():
                    apps.set_grant(conn, user_id, installed[slug], role)
        for section, value in (manifest.get("settings") or {}).items():
            try:
                business.save(conn, account_id, section, value, None)
            except business.SettingsError as exc:
                log.warning("Left out the %s settings from the export: %s", section, exc)
        for slug in manifest["apps"]:
            if slug in installed:
                apps.enable(conn, account_id, installed[slug]["id"])
        _restore_teams(conn, account_id, installed, manifest.get("teams") or [])
    return name


def _direct_grants(conn: sqlite3.Connection, user_id: str) -> dict[str, str]:
    """The roles given to the person directly (teams are exported on their own, F8)."""
    granted = apps.grants_for_user(conn, user_id)
    sources = apps.role_sources(conn, user_id)
    return {
        slug: next(s["role"] for s in sources[slug] if s["from"] == "direct")
        for slug in granted
        if any(s["from"] == "direct" for s in sources.get(slug, []))
    }


def _restore_teams(
    conn: sqlite3.Connection, account_id: str, installed: dict[str, sqlite3.Row], saved: list[dict[str, Any]]
) -> None:
    by_email = {
        r["email"]: r["id"]
        for r in conn.execute("SELECT id, email FROM users WHERE account_id = ?", (account_id,))
    }
    for t in saved:
        try:
            team_id = teams.create(conn, account_id, str(t["name"]), str(t.get("description") or ""))
        except (teams.TeamProblem, KeyError):
            continue
        team = teams.get(conn, account_id, team_id)
        assert team is not None
        for slug, role in (t.get("apps") or {}).items():
            if slug in installed and role in apps.manifest_of(installed[slug]).role_ids():
                teams.set_app(conn, team, installed[slug], role)
        teams.set_members(conn, team, [by_email[e] for e in t.get("people") or [] if e in by_email])


# ---------------------------------------------------------------------------
# Deleting an account


def purge_due(settings: Settings, conn: sqlite3.Connection) -> list[str]:
    """Delete accounts whose grace period is over: their data, backups and hub records."""
    due = conn.execute(
        "SELECT * FROM accounts WHERE delete_after IS NOT NULL AND delete_after <= ?", (now(),)
    ).fetchall()
    for account in due:
        with transaction(conn):
            for app_id in jobs.app_ids_for_account(conn, account["id"]):
                conn.execute("DELETE FROM jobs WHERE account_id = ? AND app_id = ?", (account["id"], app_id))
            conn.execute("DELETE FROM accounts WHERE id = ?", (account["id"],))
        shutil.rmtree(settings.data_dir / account["username"], ignore_errors=True)
        shutil.rmtree(settings.backup_dir / account["username"], ignore_errors=True)
        log.info("Deleted account %s after its grace period", account["username"])
    return [a["username"] for a in due]
