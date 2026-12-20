"""Keeping apps in step: the hub pushes changes, apps pull to catch anything missed.

A change in the hub (a grant, a suspension, a removal) writes a job in the same
transaction. The job runner calls the app's /_studio/ endpoints with a short-lived token
the hub signed, retrying with back-off while the app is down. Jobs carry no copy of the
user: a "user" job sends whatever the hub knows when it runs, so several quick changes
end up as one call with the latest state, and an old retry can never undo a newer change.

When a job finally gives up, the account is marked for a full resync, which runs as soon
as the app answers again. Separately, apps pull their user list hourly and on start-up.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from . import apps, jws
from .config import Settings
from .db import connect, now, transaction
from .ids import new_id
from .keys import ensure_signing_key
from .mailer import Mailer, configured_mailer

log = logging.getLogger("studiohub")

BACKOFF = (10, 30, 120, 600, 1800, 3600, 3 * 3600, 6 * 3600)
"""Seconds to wait before each retry. After the last, the job is marked failed."""


class Later(Exception):
    """The job can't run yet; try again shortly without counting it as a failure."""


Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]


SLOW_TIMEOUT = 600
"""Seconds for the few calls that take a while (an app loading the Demo module's sample business)."""


def http(
    method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float = 10
) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(
            request, timeout=timeout
        ) as response:  # internal address set by the admin
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Writing jobs (inside the caller's transaction)


def bump(conn: sqlite3.Connection, account_id: str) -> None:
    """Something apps keep about this account's people changed."""
    conn.execute("UPDATE accounts SET sync_version = sync_version + 1 WHERE id = ?", (account_id,))


def enqueue(
    conn: sqlite3.Connection,
    kind: str,
    app_id: str,
    account_id: str,
    user_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    if kind in ("user", "sync", "settings", "settings_offer", "addresses"):
        # The newest state is what gets sent, so one pending job per user (or account) is enough.
        pending = conn.execute(
            "SELECT 1 FROM jobs WHERE status = 'pending' AND started_at IS NULL AND type = ? AND app_id = ?"
            " AND account_id = ? AND user_id IS ?",
            (kind, app_id, account_id, user_id),
        ).fetchone()
        if pending:
            return
    conn.execute(
        "INSERT INTO jobs (id, type, app_id, account_id, user_id, payload, next_attempt_at, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (new_id("job"), kind, app_id, account_id, user_id, json.dumps(payload or {}), now(), now()),
    )


def user_changed(
    conn: sqlite3.Connection, user_id: str, account_id: str, app_ids: list[str] | None = None
) -> None:
    """Tell the apps this user can open (or `app_ids`, e.g. one they just lost) about them."""
    if app_ids is None:
        app_ids = [
            r["app_id"] for r in conn.execute("SELECT app_id FROM grants WHERE user_id = ?", (user_id,))
        ]
    for app_id in app_ids:
        enqueue(conn, "user", app_id, account_id, user_id)
    bump(conn, account_id)


def sessions_ended(conn: sqlite3.Connection, user_id: str, account_id: str) -> None:
    for row in conn.execute("SELECT app_id FROM grants WHERE user_id = ?", (user_id,)).fetchall():
        enqueue(conn, "revoke_sessions", row["app_id"], account_id, user_id)


# ---------------------------------------------------------------------------
# What apps are sent


def user_document(conn: sqlite3.Connection, user_id: str, app_id: str) -> dict[str, Any] | None:
    """The user as this app should know them, or None if they shouldn't be there at all.
    Field names follow SCIM (userName, name, emails, active), so full SCIM stays possible."""
    row = conn.execute(
        "SELECT u.id, u.email, u.name, u.status, g.role FROM users u"
        " JOIN grants g ON g.user_id = u.id AND g.app_id = ? WHERE u.id = ?",
        (app_id, user_id),
    ).fetchone()
    if row is None or row["status"] != "active":
        return None
    doc = {
        "id": row["id"],
        "userName": row["email"],
        "name": {"formatted": row["name"]},
        "emails": [{"value": row["email"], "primary": True}],
        "active": True,
        "role": row["role"],
    }
    from .invite_options import of as options_of

    options = options_of(conn, user_id, app_id)
    if options:
        doc["urn:studioapps:options"] = options  # chosen in the Add someone box (invite_options.py)
    return doc


def account_users(conn: sqlite3.Connection, account_id: str, app_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT u.id FROM users u JOIN grants g ON g.user_id = u.id AND g.app_id = ?"
        " WHERE u.account_id = ? AND u.status = 'active' ORDER BY u.id",
        (app_id, account_id),
    ).fetchall()
    return [doc for r in rows if (doc := user_document(conn, r["id"], app_id)) is not None]


# ---------------------------------------------------------------------------
# Running jobs


class JobRunner:
    def __init__(
        self,
        settings: Settings,
        transport: Transport = http,
        *,
        mailer: Mailer | None = None,
        batch: int = 20,
        sender_factory: Any = None,
        inspector: Any = None,
        health: bool = False,
        webhook_poster: Any = None,
        resolver: Any = None,
        http_get: Any = None,
    ) -> None:
        self.settings = settings
        self.resolver = resolver
        self.http_get = http_get
        """For app addresses' DNS and https checks (None: the real ones)."""
        self.transport = transport
        self.webhook_poster = webhook_poster
        """For automations' webhook.post steps (None: the real, guarded one)."""
        self.mailer = mailer or configured_mailer(settings)
        self.sender_factory = sender_factory
        self.inspector = inspector
        self.health = health
        """Check each app every minute (on in the hub; tests that count calls leave it off)."""
        """Docker's read-only view of containers, for health (None: no Docker here)."""
        self._checked = datetime.min.replace(tzinfo=UTC)
        self.batch = batch
        self._housekept = datetime.min.replace(tzinfo=UTC)

    def _call(
        self,
        app: sqlite3.Row,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        missing_ok: bool = False,
        headers: dict[str, str] | None = None,
        slow: bool = False,
    ) -> Any:
        """`slow`: allow SLOW_TIMEOUT seconds instead of 10 (only with the real transport)."""
        key = ensure_signing_key(self.settings)
        conn = connect(self.settings.database_path)
        try:
            install = conn.execute("SELECT install_id FROM install").fetchone()["install_id"]
        finally:
            conn.close()
        token = jws.sign(key, {"iss": install, "aud": app["slug"], "sub": "studiohub"})
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json", **(headers or {})}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        url = app["upstream"].rstrip("/") + path
        if slow and self.transport is http:
            status, reply = http(method, url, headers, data, timeout=SLOW_TIMEOUT)
        else:
            status, reply = self.transport(method, url, headers, data)
        if status == 404 and (method == "DELETE" or missing_ok):
            return None  # already gone, or an app without this endpoint
        if not 200 <= status < 300:
            raise RuntimeError(f"{method} {path} answered {status}: {reply[:200].decode(errors='replace')}")
        return json.loads(reply) if reply.strip() else None

    def _run(self, conn: sqlite3.Connection, job: sqlite3.Row) -> None:
        app = conn.execute("SELECT * FROM apps WHERE id = ?", (job["app_id"],)).fetchone()
        account = conn.execute("SELECT username FROM accounts WHERE id = ?", (job["account_id"],)).fetchone()
        if app is None or account is None:
            return
        base = f"/_studio/accounts/{account['username']}"
        kind, user_id = job["type"], job["user_id"]
        if kind == "user":
            doc = user_document(conn, user_id, app["id"])
            if doc is None:
                self._call(app, "DELETE", f"{base}/users/{user_id}")
            else:
                self._call(app, "PUT", f"{base}/users/{user_id}", doc)
        elif kind == "revoke_sessions":
            self._call(app, "POST", f"{base}/sessions/revoke", {"user_id": user_id})
        elif kind == "provision":
            from . import walls

            walls.account_folder(self.settings, conn, account["username"], app["slug"])
            self._call(app, "POST", f"{base}/provision", {"account_id": job["account_id"]})
        elif kind == "deprovision":
            self._call(app, "POST", f"{base}/deprovision", {})
        elif kind == "sync":
            self._call(app, "POST", f"{base}/sync", {})
        elif kind == "addresses":
            from . import addresses

            # Apps from before app addresses don't answer this, and needn't.
            names = addresses.of_app(conn, self.settings, app["id"], job["account_id"])
            self._call(app, "PUT", f"{base}/addresses", {"addresses": names}, missing_ok=True)
        elif kind == "settings_offer":
            from . import business

            have = self._call(app, "GET", f"{base}/settings", missing_ok=True) or {}
            with transaction(conn):
                business.record_offer(conn, job["account_id"], app["id"], dict(have.get("settings") or {}))
        elif kind == "settings":
            from . import business

            asking = conn.execute(
                "SELECT 1 FROM jobs WHERE status = 'pending' AND type = 'settings_offer' AND app_id = ?"
                " AND account_id = ? AND id != ?",
                (app["id"], job["account_id"], job["id"]),
            ).fetchone()
            if asking:
                raise Later("Waiting to hear the app's own settings first")
            self._call(app, "PUT", f"{base}/settings", business.document(conn, job["account_id"], app))
        elif kind == "import_local":
            from .imports import import_logins

            listed = self._call(app, "GET", f"{base}/local-users") or {}
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (job["account_id"],)).fetchone()
            import_logins(self.settings, self.mailer, conn, app, row, list(listed.get("data", [])))
        elif kind == "delete_local":
            local_id = json.loads(job["payload"])["local_id"]
            self._call(app, "DELETE", f"{base}/local-users/{local_id}")
            with transaction(conn):
                conn.execute(
                    "UPDATE local_imports SET local_deleted_at = ? WHERE app_id = ? AND local_user_id = ?",
                    (now(), app["id"], local_id),
                )
        else:
            raise RuntimeError(f"Unknown job type {kind!r}")

    def housekeeping(self) -> None:
        """Scheduled backups, deleting accounts whose grace period is over, and History over a year old."""
        from .backups import backup, due_for_backup, purge_due
        from .keys import rotate

        if rotate(self.settings):
            log.info("Made a new signing key; the previous one stays published for a while")
        from .runner import catalog_is_stale, refresh_catalog

        if catalog_is_stale(self.settings):
            try:
                log.info("Catalog refreshed: %d apps offered", refresh_catalog(self.settings))
            except Exception as exc:
                log.warning("Couldn't refresh the app catalog: %s", exc)
        conn = connect(self.settings.database_path)
        try:
            from . import __version__
            from .runner import auto_update_hub

            try:
                if auto_update_hub(self.settings, conn, __version__):
                    log.info("A newer StudioHub is in the catalog; updating to it (automatic updates are on)")
            except Exception as exc:
                log.warning("Couldn't start the automatic StudioHub update: %s", exc)
            from .updates import auto_update_apps

            try:
                auto_update_apps(self.settings, conn)
            except Exception as exc:
                log.warning("Couldn't start automatic app updates: %s", exc)
            from .domain import expire
            from .runner import request

            if not self.settings.hosted and expire(conn):
                log.info("The old domain's 30 days are over; it no longer redirects")
                with transaction(conn):
                    request(conn, "reload_routes")
            self.check_addresses(conn)
            for account in due_for_backup(self.settings, conn):
                try:
                    backup(self.settings, conn, account, "scheduled")
                except Exception:
                    log.exception("Backup of %s failed", account["username"])
            purge_due(self.settings, conn)
            from .backups import server_backup, server_backup_due

            if server_backup_due(self.settings, conn):
                try:
                    server_backup(self.settings, conn)
                except Exception:
                    log.exception("Backing up the server's own folders failed")
            from .appmail import trim as trim_mail
            from .audit import trim
            from .dashboard import trim as trim_activity

            with transaction(conn):
                if gone := trim(conn):
                    log.info("Removed %d History entries over a year old", gone)
                trim_activity(conn)
                trim_mail(conn)
                from .automations import trim as trim_runs

                trim_runs(conn)
        finally:
            conn.close()

    def tick(self, moment: datetime | None = None) -> int:
        """Run the jobs that are due. Returns how many ran (succeeded or not)."""
        at = moment or datetime.now(UTC)
        if (at - self._housekept).total_seconds() >= 300:
            self._housekept = at
            try:
                self.housekeeping()
            except Exception:
                log.exception("Housekeeping failed")
        conn = connect(self.settings.database_path)
        try:
            due = conn.execute(
                "SELECT * FROM jobs WHERE status = 'pending' AND next_attempt_at <= ?"
                " ORDER BY next_attempt_at, created_at, rowid LIMIT ?",
                (_iso(at), self.batch),
            ).fetchall()
            for job in due:
                # From here on, a change is a job of its own: this one has read what it sends.
                with transaction(conn):
                    conn.execute("UPDATE jobs SET started_at = ? WHERE id = ?", (_iso(at), job["id"]))
                try:
                    self._run(conn, job)
                except Later as exc:
                    with transaction(conn):
                        conn.execute(
                            "UPDATE jobs SET next_attempt_at = ?, last_error = ?, started_at = NULL"
                            " WHERE id = ?",
                            (_iso(at + timedelta(seconds=5)), str(exc), job["id"]),
                        )
                except Exception as exc:
                    self._failed(conn, job, str(exc), at)
                else:
                    self._done(conn, job, at)
            if self.health and (at - self._checked).total_seconds() >= 60:
                self._checked = at
                self.check_health(conn, at)
                self.refresh_figures(conn)
            return (
                len(due) + self.run_automations(conn, at) + self.send_mail(conn, at) + self.run_demo(conn, at)
            )
        finally:
            conn.close()

    def check_addresses(self, conn: sqlite3.Connection) -> None:
        """App addresses still waiting for DNS or a certificate (addresses.py). Caddy is rewritten
        by the runner's reload_routes job."""
        from . import addresses
        from .domain import resolve
        from .runner import http_get, request

        def reload(conn: sqlite3.Connection) -> None:
            with transaction(conn):
                request(conn, "reload_routes")

        try:
            addresses.check_due(
                self.settings, conn, resolver=self.resolver or resolve,
                write=reload if self.settings.edge_sites_dir else None, get=self.http_get or http_get,
            )  # fmt: skip
        except Exception:
            log.exception("Checking app addresses failed")

    def run_demo(self, conn: sqlite3.Connection, at: datetime) -> int:
        """Load or reset one sample business (README "Demo accounts"), if one is waiting."""
        from . import demo

        row = demo.next_run(conn, at)
        if row is None:
            return 0
        demo.run(self.settings, conn, row, self._call)
        return 1

    def run_automations(self, conn: sqlite3.Connection, at: datetime) -> int:
        """Automation steps that are due (design §6.2)."""
        from . import automations, webhooks

        engine = automations.Engine(
            self.settings, self.transport, self.webhook_poster or webhooks.poster(self.settings.hosted)
        )
        try:
            return automations.run_due(engine, conn, at, self.batch)
        except Exception:
            log.exception("Running automations failed")
            return 0

    def refresh_figures(self, conn: sqlite3.Connection) -> None:
        """Each app's Home figures for each account, every 10 minutes (design §7.1)."""
        from . import dashboard

        try:
            dashboard.refresh_due(self.settings, conn, self.transport)
        except Exception:
            log.exception("Fetching Home figures failed")

    def check_health(self, conn: sqlite3.Connection, at: datetime) -> None:
        """Every app, every minute (design §8.1)."""
        from . import health

        try:
            health.check_all(
                conn, call=self._call, inspector=self.inspector, mailer=self.mailer,
                base_url=self.settings.base_url, moment=at,
            )  # fmt: skip
        except Exception:
            log.exception("Health checks failed")

    def send_mail(self, conn: sqlite3.Connection, at: datetime) -> int:
        """Email apps handed to the hub (design §5.3)."""
        from . import appmail

        return appmail.send_due(
            conn, self.settings, call=self._call, server_mailer=self.mailer,
            factory=self.sender_factory or appmail.sender_for, moment=at,
        )  # fmt: skip

    def _done(self, conn: sqlite3.Connection, job: sqlite3.Row, at: datetime) -> None:
        with transaction(conn):
            conn.execute(
                "UPDATE jobs SET status = 'done', finished_at = ? WHERE id = ?", (_iso(at), job["id"])
            )
            # The app answers again: anything that gave up earlier is covered by a full resync.
            gave_up = conn.execute(
                "UPDATE jobs SET status = 'done', last_error = last_error || ' (superseded by a resync)'"
                " WHERE status = 'failed' AND app_id = ? AND account_id = ?",
                (job["app_id"], job["account_id"]),
            ).rowcount
            if gave_up:
                enqueue(conn, "sync", job["app_id"], job["account_id"])

    def _failed(self, conn: sqlite3.Connection, job: sqlite3.Row, error: str, at: datetime) -> None:
        attempts = job["attempts"] + 1
        with transaction(conn):
            if attempts > len(BACKOFF):
                conn.execute(
                    "UPDATE jobs SET status = 'failed', attempts = ?, last_error = ?, finished_at = ?"
                    " WHERE id = ?",
                    (attempts, error[:500], _iso(at), job["id"]),
                )
                log.warning("Gave up on job %s (%s): %s", job["id"], job["type"], error)
            else:
                retry = at + timedelta(seconds=BACKOFF[attempts - 1])
                conn.execute(
                    "UPDATE jobs SET attempts = ?, last_error = ?, next_attempt_at = ?, started_at = NULL"
                    " WHERE id = ?",
                    (attempts, error[:500], _iso(retry), job["id"]),
                )

    def run(self, stop: threading.Event, idle_seconds: float = 1.0) -> None:
        log.info("Job runner started")
        while not stop.is_set():
            try:
                ran = self.tick()
            except Exception:
                log.exception("Job runner tick failed")
                ran = 0
            if not ran:
                stop.wait(idle_seconds)
        log.info("Job runner stopped")


def app_ids_for_account(conn: sqlite3.Connection, account_id: str) -> list[str]:
    return [r["id"] for r in apps.account_apps(conn, account_id)]
