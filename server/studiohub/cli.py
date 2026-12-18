"""Command line: `studiohub serve | migrate | backup | version`."""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

from . import __version__
from .config import Settings
from .db import connect, migrate, now, transaction


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    # Behind Caddy the hub is only reachable through the proxy, so it trusts the
    # proxy's X-Forwarded-For (for login limits).
    trusted = os.environ.get("STUDIOHUB_TRUSTED_PROXIES", "127.0.0.1")
    if args.dev:
        from . import devmode

        devmode.start_web_watch()
        devmode.open_browser_when_ready(Settings.from_env().base_url)
    uvicorn.run(
        "studiohub.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        proxy_headers=True,
        forwarded_allow_ips=trusted,
    )
    return 0


def _migrate(_: argparse.Namespace) -> int:
    applied = migrate(Settings.from_env())
    print("Applied: " + ", ".join(applied) if applied else "Database is up to date.")
    return 0


def _backup(args: argparse.Namespace) -> int:
    """A consistent copy of hub.db while the hub keeps running (SQLite's online backup)."""
    from pathlib import Path

    settings = Settings.from_env()
    target = Path(args.path) if args.path else settings.backup_dir / f"hub-{now()[:19].replace(':', '')}.db"
    target.parent.mkdir(parents=True, exist_ok=True)
    source = connect(settings.database_path)
    destination = sqlite3.connect(target)
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    print(target)
    return 0


def _register_app(args: argparse.Namespace) -> int:
    """Add an app by hand from its manifest file, and turn it on for accounts."""
    import json
    from pathlib import Path

    from pydantic import ValidationError

    from . import apps

    settings = Settings.from_env()
    migrate(settings)
    try:
        if args.manifest.startswith(("http://", "https://")):
            import urllib.request

            with urllib.request.urlopen(args.manifest, timeout=10) as response:
                raw = response.read().decode()
        else:
            raw = Path(args.manifest).read_text(encoding="utf-8")
        manifest = apps.Manifest.model_validate(json.loads(raw))
    except (OSError, ValueError, ValidationError) as exc:
        print(f"Can't use that manifest: {exc}", file=sys.stderr)
        return 2
    conn = connect(settings.database_path)
    credential = None
    try:
        with transaction(conn):
            known = conn.execute(
                "SELECT credential_hash FROM apps WHERE slug = ?", (manifest.slug,)
            ).fetchone()
            app_id = apps.register(conn, manifest, args.upstream)
            if args.new_credential or not (known and known["credential_hash"]):
                credential = apps.new_credential(conn, app_id)
            query = "SELECT id, username FROM accounts" + ("" if args.all else " WHERE username = ?")
            targets = conn.execute(query, () if args.all else (args.account,)).fetchall()
            for account in targets:
                apps.enable(conn, account["id"], app_id)
    finally:
        conn.close()
    names = ", ".join(a["username"] for a in targets) or "no accounts"
    print(f"Registered {manifest.name} at /{manifest.slug}/ -> {args.upstream}; enabled for {names}.")
    if credential:
        if args.credential_file:
            path = Path(args.credential_file)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(credential + "\n", encoding="utf-8")
            path.chmod(0o600)
            print(f"Its credential for the hub's API is in {path} (STUDIO_APP_CREDENTIAL_FILE).")
        else:
            print("\nGive the app this credential for the hub's API (STUDIO_APP_CREDENTIAL):")
            print(f"\n    {credential}\n")
            print("Copy it now: it won't be shown again. --new-credential makes another.")
    return 0


def _reset_password(args: argparse.Namespace) -> int:
    """For a self-hosted owner locked out of their own install: run on the server."""
    import secrets

    from .accounts import hash_password
    from .schemas import normalise_email

    settings = Settings.from_env()
    migrate(settings)
    conn = connect(settings.database_path)
    password = secrets.token_urlsafe(12)
    try:
        with transaction(conn):
            row = conn.execute(
                "SELECT u.id FROM users u JOIN accounts a ON a.id = u.account_id"
                " WHERE u.email = ? AND (? = '' OR a.username = ?)",
                (normalise_email(args.email), args.account, args.account),
            ).fetchall()
            if len(row) != 1:
                print(
                    "No user with that email."
                    if not row
                    else "That email is in several accounts: add --account.",
                    file=sys.stderr,
                )
                return 1
            conn.execute(
                "UPDATE users SET password_hash = ?, status = 'active' WHERE id = ?",
                (hash_password(password), row[0]["id"]),
            )
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (row[0]["id"],))
    finally:
        conn.close()
    print(
        f"New password for {args.email}:\n\n    {password}\n\n"
        "Signed out everywhere. Change it after signing in."
    )
    return 0


def _reset_two_step(args: argparse.Namespace) -> int:
    """For a self-hosted owner who lost their phone and recovery codes: run on the server (F9).
    Their password still works; they can set two-step up again after signing in."""
    from . import audit, twostep
    from .schemas import normalise_email

    settings = Settings.from_env()
    migrate(settings)
    conn = connect(settings.database_path)
    try:
        with transaction(conn):
            rows = conn.execute(
                "SELECT u.id, u.account_id, u.email FROM users u JOIN accounts a ON a.id = u.account_id"
                " WHERE u.email = ? AND (? = '' OR a.username = ?)",
                (normalise_email(args.email), args.account, args.account),
            ).fetchall()
            if len(rows) != 1:
                print(
                    "No user with that email."
                    if not rows
                    else "That email is in several accounts: add --account.",
                    file=sys.stderr,
                )
                return 1
            gone = twostep.clear(conn, rows[0]["id"])
            audit.record(
                conn, account_id=rows[0]["account_id"], actor=audit.SYSTEM, kind="security",
                action="two_step.reset",
                summary=f"Cleared {rows[0]['email']}'s two-step sign-in on the server",
                target_type="user", target_id=rows[0]["id"],
            )  # fmt: skip
    finally:
        conn.close()
    print(
        f"Cleared {gone} two-step sign-in method{'s' if gone != 1 else ''} for {args.email}. They can sign in"
        " with their password now. If the account requires two-step, they'll set it up again."
    )
    return 0


def _adopt_data(args: argparse.Namespace) -> int:
    """Bring an app's existing data (from when it ran on its own) into an account's folder."""
    import shutil
    from pathlib import Path

    from . import jobs, usernames, walls

    settings = Settings.from_env()
    migrate(settings)
    source = Path(args.source).resolve()
    if not source.is_dir() or not any(source.iterdir()):
        print(f"Nothing to bring over: {source} is empty or missing.", file=sys.stderr)
        return 1
    if usernames.problem(args.account) or not args.app.replace("-", "").isalnum():
        print("That account or app name isn't valid.", file=sys.stderr)
        return 2
    target = settings.data_dir / args.account / args.app
    if target.exists() and any(target.iterdir()):
        print(f"{target} already has data: not overwriting it.", file=sys.stderr)
        return 1
    conn = connect(settings.database_path)
    try:
        account = conn.execute("SELECT id FROM accounts WHERE username = ?", (args.account,)).fetchone()
        if account is None:
            print(f"No account {args.account!r}.", file=sys.stderr)
            return 1
        shutil.copytree(source, target, dirs_exist_ok=True)
        walls.settle(settings, conn, args.account)
        app = conn.execute("SELECT id FROM apps WHERE slug = ?", (args.app,)).fetchone()
        enabled = (
            app
            and conn.execute(
                "SELECT 1 FROM account_apps WHERE account_id = ? AND app_id = ?", (account["id"], app["id"])
            ).fetchone()
        )
        if enabled:
            with transaction(conn):
                jobs.enqueue(conn, "import_local", app["id"], account["id"])
    finally:
        conn.close()
    print(f"Copied {source} to {target}.")
    print(
        "The app's own logins will be moved to StudioHub now."
        if enabled
        else f"Now turn {args.app} on for {args.account} (studiohub register-app ... "
        f"--account {args.account}): its own logins are then moved to StudioHub."
    )
    return 0


def _export_account(args: argparse.Namespace) -> int:
    from pathlib import Path

    from .backups import export

    settings = Settings.from_env()
    migrate(settings)
    conn = connect(settings.database_path)
    try:
        account = conn.execute("SELECT * FROM accounts WHERE username = ?", (args.account,)).fetchone()
        if account is None:
            print(f"No account {args.account!r}.", file=sys.stderr)
            return 1
        Path(args.out).write_bytes(export(settings, conn, account))
    finally:
        conn.close()
    print(f"Exported {args.account} to {args.out}")
    return 0


def _import_account(args: argparse.Namespace) -> int:
    from pathlib import Path

    from .backups import import_account

    settings = Settings.from_env()
    migrate(settings)
    conn = connect(settings.database_path)
    try:
        name = import_account(settings, conn, Path(args.file).read_bytes(), username=args.as_name)
    except (ValueError, KeyError, OSError) as exc:
        print(f"Couldn't import that: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(f"Imported account {name}. Its people sign in with the passwords they had.")
    return 0


def _backup_account(args: argparse.Namespace) -> int:
    from .backups import backup

    settings = Settings.from_env()
    migrate(settings)
    conn = connect(settings.database_path)
    try:
        account = conn.execute("SELECT * FROM accounts WHERE username = ?", (args.account,)).fetchone()
        if account is None:
            print(f"No account {args.account!r}.", file=sys.stderr)
            return 1
        result = backup(settings, conn, account, "manual")
    finally:
        conn.close()
    print(settings.backup_dir / result["path"])
    return 0


def _runner_job(args: argparse.Namespace) -> int:
    """Queue a job for the runner in the hub process, and print it as it finishes."""
    import time

    from . import runner

    settings = Settings.from_env()
    migrate(settings)
    conn = connect(settings.database_path)
    try:
        with transaction(conn):
            install_id = runner.request(
                conn, args.job, getattr(args, "slug", "") or "", getattr(args, "image", "") or ""
            )
        print(f"Queued {args.job} ({install_id}).", "Waiting for the hub's runner…" if args.wait else "")
        if not args.wait:
            return 0
        for _ in range(600):
            row = conn.execute("SELECT status, log FROM installs WHERE id = ?", (install_id,)).fetchone()
            if row["status"] in ("done", "failed"):
                print(row["log"])
                return 0 if row["status"] == "done" else 1
            time.sleep(1)
    finally:
        conn.close()
    print("Still running; check Account > Apps.")
    return 1


def _caddyfile(args: argparse.Namespace) -> int:
    """Print a Caddyfile that routes every registered app through the hub."""
    from .gateway import caddyfile

    settings = Settings.from_env()
    migrate(settings)
    conn = connect(settings.database_path)
    try:
        rows = conn.execute("SELECT * FROM apps WHERE status = 'installed' ORDER BY slug").fetchall()
    finally:
        conn.close()
    print(caddyfile(rows, site=args.site, hub=args.hub), end="")
    return 0


def _version(_: argparse.Namespace) -> int:
    print(__version__)
    return 0


def _open_backup(args: argparse.Namespace) -> int:
    from .sealed import SealedError, open_sealed

    try:
        folder = open_sealed(args.file, args.key, args.to)
    except (OSError, SealedError) as exc:
        print(f"Couldn't open {args.file}: {exc}", file=sys.stderr)
        return 1
    print(folder)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="studiohub", description="StudioHub server")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="Run the hub (applies migrations)")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8090)
    serve.add_argument(
        "--dev", action="store_true", help="Rebuild the web app on save and open the browser (F5)"
    )
    serve.set_defaults(run=_serve)

    commands.add_parser("migrate", help="Apply database migrations").set_defaults(run=_migrate)
    backup = commands.add_parser("backup", help="Copy hub.db safely while the hub runs; prints the path")
    backup.add_argument("path", nargs="?", help="Where to write it (default: _hub/backups/)")
    backup.set_defaults(run=_backup)
    register = commands.add_parser("register-app", help="Add an app from its manifest and turn it on")
    register.add_argument(
        "--manifest", required=True, help="The app's manifest: a JSON file, or its /_studio/manifest URL"
    )
    register.add_argument(
        "--upstream", required=True, help="Where the gateway reaches it, e.g. http://mail:8080"
    )
    register.add_argument(
        "--credential-file", help="Write the app's hub credential here instead of printing it"
    )
    register.add_argument("--new-credential", action="store_true", help="Replace the app's hub credential")
    which = register.add_mutually_exclusive_group(required=True)
    which.add_argument("--account", help="Turn it on for this account (its short name)")
    which.add_argument("--all", action="store_true", help="Turn it on for every account")
    register.set_defaults(run=_register_app)

    reset = commands.add_parser("reset-password", help="Set a new random password for a locked-out user")
    reset.add_argument("--email", required=True)
    reset.add_argument("--account", default="", help="The account's short name, if the email is in several")
    reset.set_defaults(run=_reset_password)

    two = commands.add_parser("reset-2fa", help="Clear a locked-out person's two-step sign-in")
    two.add_argument("email")
    two.add_argument("--account", default="", help="The account's short name, if the email is in several")
    two.set_defaults(run=_reset_two_step)

    adopt = commands.add_parser("adopt-data", help="Bring an app's existing data into an account")
    adopt.add_argument("--app", required=True, help="The app's slug, e.g. mail")
    adopt.add_argument("--account", required=True, help="The account's short name")
    adopt.add_argument("--from", dest="source", required=True, help="The app's old data folder")
    adopt.set_defaults(run=_adopt_data)

    out = commands.add_parser("export-account", help="Write an account (people and app data) to a zip")
    out.add_argument("--account", required=True)
    out.add_argument("--out", required=True, help="The zip file to write")
    out.set_defaults(run=_export_account)

    into = commands.add_parser("import-account", help="Create an account from an export")
    into.add_argument("--file", required=True)
    into.add_argument("--as", dest="as_name", help="A different short name for it here")
    into.set_defaults(run=_import_account)

    snap = commands.add_parser("backup-account", help="Back up one account's app data now")
    snap.add_argument("--account", required=True)
    snap.set_defaults(run=_backup_account)

    runner_jobs = (
        ("install_app", "Install an app"),
        ("update_app", "Update an app to an image"),
        ("remove_app", "Remove an app (its data is kept)"),
        ("update_hub", "Update StudioHub itself"),
        ("reload_routes", "Load the gateway's routes into Caddy again"),
    )
    for job, text in runner_jobs:
        sub = commands.add_parser(job.replace("_", "-"), help=text)
        if job in ("install_app", "update_app", "remove_app"):
            sub.add_argument("--slug", required=True)
        if job in ("install_app", "update_app", "update_hub"):
            sub.add_argument("--image", required=True, help="registry/name@sha256:…")
        sub.add_argument("--wait", action="store_true", help="Wait and print what happened")
        sub.set_defaults(run=_runner_job, job=job)

    caddy = commands.add_parser("caddyfile", help="Print a Caddyfile for the registered apps")
    caddy.add_argument("--site", default=":8000", help="Caddy's site address (default :8000)")
    caddy.add_argument("--hub", default="127.0.0.1:8090", help="Where Caddy reaches the hub")
    caddy.set_defaults(run=_caddyfile)

    sealed_copy = commands.add_parser(
        "open-backup", help="Decrypt an off-site copy (….tar.gz.age) with the recovery key, into a folder"
    )
    sealed_copy.add_argument("file", type=Path)
    sealed_copy.add_argument(
        "--key", type=Path, required=True, help="The recovery key file (or the backup key)"
    )
    sealed_copy.add_argument("--to", type=Path, default=Path("."), help="Where to put the backup's folder")
    sealed_copy.set_defaults(run=_open_backup)
    commands.add_parser("version", help="Print the version").set_defaults(run=_version)

    args = parser.parse_args(argv)
    result: int = args.run(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
