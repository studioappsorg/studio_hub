"""Moving an app's own logins over to StudioHub.

When an app is turned on for an account, the hub asks it for any logins it kept itself
(GET /_studio/accounts/<account>/local-users). Each becomes a StudioHub user with access to
that app, merged into an existing user with the same email if there is one. The owner and
admins are told who moved; each person is emailed a link to choose a StudioHub password,
and once they have, the hub tells the app to delete the old login.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import accounts, apps, emailbrand, jobs, links, messages
from .config import Settings
from .db import now, transaction
from .mailer import Mailer
from .tenancy import account_url


def import_logins(
    settings: Settings,
    mailer: Mailer,
    conn: sqlite3.Connection,
    app: sqlite3.Row,
    account: sqlite3.Row,
    logins: list[dict[str, Any]],
) -> list[str]:
    """Import `logins` (each {id, email, name, role}). Returns the emails of everyone moved."""
    manifest = apps.manifest_of(app)
    moved: list[tuple[sqlite3.Row, str | None]] = []
    with transaction(conn):
        for login in logins:
            local_id = str(login["id"])
            if conn.execute(
                "SELECT 1 FROM local_imports WHERE app_id = ? AND local_user_id = ?", (app["id"], local_id)
            ).fetchone():
                continue  # already moved
            email = str(login["email"]).strip().lower()
            role = login.get("role") if login.get("role") in manifest.role_ids() else manifest.default_role
            user = conn.execute(
                "SELECT * FROM users WHERE account_id = ? AND email = ?", (account["id"], email)
            ).fetchone()
            if user is None:
                user_id = accounts.create_user(
                    conn, account_id=account["id"], email=email, name=str(login.get("name") or ""),
                    role="user", password=None,
                )  # fmt: skip
                user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if apps.grants_for_user(conn, user["id"]).get(app["slug"]) is None:
                apps.set_grant(conn, user["id"], app, str(role))
            conn.execute(
                "INSERT INTO local_imports (user_id, app_id, local_user_id, imported_at) VALUES (?, ?, ?, ?)",
                (user["id"], app["id"], local_id, now()),
            )
            if user["status"] == "active":
                # They already sign in with StudioHub: the old login can go now.
                conn.execute(
                    "UPDATE local_imports SET password_set_at = ? WHERE app_id = ? AND local_user_id = ?",
                    (now(), app["id"], local_id),
                )
                jobs.enqueue(
                    conn, "delete_local", app["id"], account["id"], user["id"], {"local_id": local_id}
                )
                jobs.user_changed(conn, user["id"], account["id"], [app["id"]])
                moved.append((user, None))
            else:
                token = links.create(conn, user["id"], "invite")
                conn.execute(
                    "UPDATE local_imports SET link_sent_at = ? WHERE app_id = ? AND local_user_id = ?",
                    (now(), app["id"], local_id),
                )
                moved.append((user, token))
        admins = conn.execute(
            "SELECT u.email, u.name FROM users u JOIN account_roles r ON r.user_id = u.id"
            " WHERE u.account_id = ? AND r.role IN ('owner', 'admin') AND u.status = 'active'",
            (account["id"],),
        ).fetchall()
    address = account_url(settings, account)
    for user, invite in moved:
        if invite:
            mailer.send(
                emailbrand.branded(conn, account["id"], messages.moved(
                    to=user["email"], name=user["name"], app=app["name"], account=account["display_name"],
                    link=f"{address}/invite/{invite}",
                ), account["display_name"])
            )  # fmt: skip
    if moved:
        people = [f"{u['name']} <{u['email']}>" if u["name"] else u["email"] for u, _ in moved]
        for admin in admins:
            mailer.send(
                emailbrand.branded(conn, account["id"], messages.imported(
                    to=admin["email"], name=admin["name"], app=app["name"], account=account["display_name"],
                    people=people, address=address,
                ), account["display_name"])
            )  # fmt: skip
    return [u["email"] for u, _ in moved]


def password_chosen(conn: sqlite3.Connection, user_id: str, account_id: str) -> None:
    """They've chosen a StudioHub password: their old app logins can go (call inside a transaction)."""
    rows = conn.execute(
        "SELECT app_id, local_user_id FROM local_imports WHERE user_id = ? AND password_set_at IS NULL",
        (user_id,),
    ).fetchall()
    for row in rows:
        conn.execute(
            "UPDATE local_imports SET password_set_at = ? WHERE app_id = ? AND local_user_id = ?",
            (now(), row["app_id"], row["local_user_id"]),
        )
        jobs.enqueue(
            conn, "delete_local", row["app_id"], account_id, user_id, {"local_id": row["local_user_id"]}
        )


def pending_for(conn: sqlite3.Connection, user_id: str) -> list[str]:
    """Names of apps this person moved from and still has to choose a password for."""
    rows = conn.execute(
        "SELECT a.name FROM local_imports li JOIN apps a ON a.id = li.app_id"
        " WHERE li.user_id = ? AND li.password_set_at IS NULL ORDER BY a.name",
        (user_id,),
    ).fetchall()
    return [r["name"] for r in rows]
