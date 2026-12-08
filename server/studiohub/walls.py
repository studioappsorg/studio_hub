"""Walls between apps: each app runs as a user of its own, and its folders are open to nobody else.

Every app's container mounts the whole data folder, because each app keeps its part of every
account in `<account>/<app>/`. What stops one app from reading another's is the files' owner:

    <data>/                  the hub's (root); apps may look but not write
    <data>/_hub/             the hub's alone
    <data>/_apps/<app>/      that app's alone
    <data>/<account>/        the hub's; apps may look but not write
    <data>/<account>/<app>/  that app's alone, made by the hub when the app is turned on

An app's user is a number kept in `server_state`. Until StudioHub 0.9.5 every app ran as the same
one (`app_uid`), so any of them could read all of it. The runner moves such an app over by itself
(see Runner.queue_walls); until then it's "not walled", and its user is still `app_uid`.

Only the hub running as root, as it does on a server, can give files away. On a developer's
machine everything is one user and none of this applies.
"""

from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
from pathlib import Path

from .config import Settings

log = logging.getLogger("studiohub")


def on() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


# --------------------------------------------------------------------------- whose is whose


def _get(conn: sqlite3.Connection, key: str) -> str:
    row = conn.execute("SELECT value FROM server_state WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else ""


def _put(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO server_state (key, value) VALUES (?, ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def walled(conn: sqlite3.Connection, slug: str) -> bool:
    return _get(conn, f"app_walled:{slug}") == "1"


def set_walled(conn: sqlite3.Connection, slug: str) -> None:
    _put(conn, f"app_walled:{slug}", "1")


def own_user(settings: Settings, conn: sqlite3.Connection, slug: str) -> int:
    """The user number set aside for this app, and no other, ever. Call inside a transaction."""
    given = _get(conn, f"app_user:{slug}")
    if given:
        return int(given)
    used = [
        int(r["value"]) for r in conn.execute("SELECT value FROM server_state WHERE key LIKE 'app_user:%'")
    ]
    number = max([settings.app_uid, *used]) + 1
    _put(conn, f"app_user:{slug}", str(number))
    return number


def user_of(settings: Settings, conn: sqlite3.Connection, slug: str) -> int:
    """The user an app runs as now."""
    given = _get(conn, f"app_user:{slug}")
    return int(given) if given and walled(conn, slug) else settings.app_uid


# --------------------------------------------------------------------------- folders


def _shared(folder: Path) -> None:
    """A folder apps' folders go in: apps may go through it, and only the hub may change it."""
    folder.mkdir(parents=True, exist_ok=True)
    if on():
        os.chown(folder, 0, 0, follow_symlinks=False)
        folder.chmod(0o755)


def _shut(folder: Path) -> None:
    os.chown(folder, 0, 0)
    folder.chmod(0o700)


def _give(folder: Path, user: int) -> None:
    """The folder, and everything in it, to `user` alone. Never follows a link out of it."""
    folder.mkdir(parents=True, exist_ok=True)
    if not on():
        return
    os.chown(folder, user, user, follow_symlinks=False)
    folder.chmod(0o700)
    # By open folder, not by path, so an app that's running can't swap one for a link meanwhile.
    for _, folders, files, opened in os.fwalk(folder, follow_symlinks=False):
        for name in (*folders, *files):
            with contextlib.suppress(FileNotFoundError):  # an app's passing file, such as -wal
                os.chown(name, user, user, dir_fd=opened, follow_symlinks=False)


def _account_folders(settings: Settings) -> list[Path]:
    if not settings.data_dir.is_dir():
        return []
    return sorted(
        folder
        for folder in settings.data_dir.iterdir()
        if folder.is_dir() and not folder.is_symlink() and not folder.name.startswith(("_", "."))
    )


def app_folder(settings: Settings, conn: sqlite3.Connection, slug: str) -> None:
    """`_apps/<app>/`, for what isn't any one account's (Campaign keeps its people and keys there)."""
    _shared(settings.data_dir / "_apps")
    _give(settings.data_dir / "_apps" / slug, user_of(settings, conn, slug))


def account_folder(settings: Settings, conn: sqlite3.Connection, account: str, slug: str) -> None:
    """`<account>/<app>/`, ready for the app to use. It can't make it: `<account>/` is the hub's."""
    _shared(settings.data_dir / account)
    folder = settings.data_dir / account / slug
    if not folder.exists() or (on() and folder.stat().st_uid != user_of(settings, conn, slug)):
        _give(folder, user_of(settings, conn, slug))


def settle(settings: Settings, conn: sqlite3.Connection, account: str) -> None:
    """After the hub has put files in an account's folder itself (a restore, an import): each app
    gets its own again. A folder no installed app has is nobody's until that app is installed."""
    folder = settings.data_dir / account
    _shared(folder)
    installed = {r["slug"] for r in conn.execute("SELECT slug FROM apps WHERE status = 'installed'")}
    for part in sorted(folder.iterdir()):
        if part.is_dir() and not part.is_symlink():
            _give(part, user_of(settings, conn, part.name) if part.name in installed else 0)


def hand_over(settings: Settings, conn: sqlite3.Connection, slug: str, user: int) -> None:
    """All of an app's data, in every account, to `user`. The app mustn't be running."""
    _shared(settings.data_dir)
    _shared(settings.data_dir / "_apps")
    _give(settings.data_dir / "_apps" / slug, user)
    has = {
        r["username"]
        for r in conn.execute(
            "SELECT ac.username FROM accounts ac JOIN account_apps aa ON aa.account_id = ac.id"
            " JOIN apps a ON a.id = aa.app_id WHERE a.slug = ?",
            (slug,),
        )
    }
    for account in _account_folders(settings):
        _shared(account)
        if account.name in has or (account / slug).is_dir():
            _give(account / slug, user)
    for name in has:
        _shared(settings.data_dir / name)
        _give(settings.data_dir / name / slug, user)


def mend(settings: Settings, conn: sqlite3.Connection) -> None:
    """When the hub starts: put right any folder that isn't its app's. A StudioHub from before
    walls gives whole accounts to the one user, so going back to one for a while leaves some."""
    if not on():
        return
    _shut(settings.data_dir / "_hub")  # as bootstrap.sh makes it: hub.db, the keys and the backups
    for row in conn.execute("SELECT slug FROM apps WHERE status = 'installed'").fetchall():
        slug = row["slug"]
        if not walled(conn, slug):
            continue
        app_folder(settings, conn, slug)
        for account in _account_folders(settings):
            if (account / slug).is_dir():
                account_folder(settings, conn, account.name, slug)
