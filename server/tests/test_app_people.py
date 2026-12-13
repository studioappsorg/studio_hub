"""0.14: apps adding their own staff, like Bookings' instructors."""

from __future__ import annotations

from fastapi.testclient import TestClient

from studiohub import apps
from studiohub.config import Settings
from studiohub.db import connect, transaction
from tests.conftest import CaptureMailer

ROLES = [
    {"id": "owner", "name": "Owner"},
    {"id": "manager", "name": "Manager"},
    {"id": "user", "name": "Team member"},
]
BOOKINGS = {"contract": 2, "roles": ROLES, "default_role": "user", "slug": "bookings", "name": "Bookings"}
PEOPLE = "/_hub/api/apps/bookings/accounts/acme-bakery/people"


def setup(settings: Settings) -> tuple[str, str, str]:
    """Bookings, and the owner's id; returns (credential, owner id, account id)."""
    conn = connect(settings.database_path)
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        owner = conn.execute("SELECT id FROM users WHERE account_id = ?", (account,)).fetchone()["id"]
        app_id = apps.register(conn, apps.Manifest.model_validate(BOOKINGS), "http://127.0.0.1:9100")
        cred = apps.new_credential(conn, app_id)
        apps.enable(conn, account, app_id)
    conn.close()
    return cred, owner, account


def auth(cred: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {cred}"}


def one(settings: Settings, sql: str, *args: object) -> object:
    conn = connect(settings.database_path)
    try:
        row = conn.execute(sql, args).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def test_someone_new_is_invited_with_this_app_only(
    client: TestClient, settings: Settings, owner: dict[str, str], mailer: CaptureMailer
) -> None:
    cred, me, _ = setup(settings)
    r = client.put(
        PEOPLE,
        json={"name": "Mei Tan", "email": "Mei@Example.com", "role": "user", "by": me},
        headers=auth(cred),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["invited"] and body["status"] == "invited" and body["email_problem"] is None
    assert any("mei@example.com" in m.to for m in mailer.sent)
    assert one(settings, "SELECT role FROM grants WHERE user_id = ?", body["user_id"]) == "user"
    assert one(settings, "SELECT role FROM account_roles WHERE user_id = ?", body["user_id"]) == "user"
    assert (
        one(settings, "SELECT actor_name FROM audit WHERE action = 'user.invited'")
        == "Bookings, for Ada Owner"
    )

    # Asking again changes nothing and sends no second invite.
    sent = len(mailer.sent)
    again = client.put(
        PEOPLE, json={"email": "mei@example.com", "role": "user", "by": me}, headers=auth(cred)
    )
    assert (
        again.json()["user_id"] == body["user_id"]
        and not again.json()["invited"]
        and len(mailer.sent) == sent
    )

    # Taking Bookings away leaves them in the account.
    gone = client.delete(f"{PEOPLE}/{body['user_id']}", params={"by": me}, headers=auth(cred))
    assert gone.status_code == 204
    assert one(settings, "SELECT COUNT(*) FROM grants WHERE user_id = ?", body["user_id"]) == 0
    assert one(settings, "SELECT COUNT(*) FROM users WHERE id = ?", body["user_id"]) == 1


def test_what_apps_cant_do(client: TestClient, settings: Settings, owner: dict[str, str]) -> None:
    cred, me, _ = setup(settings)
    owner_role = client.put(
        PEOPLE, json={"email": "x@example.com", "role": "owner", "by": me}, headers=auth(cred)
    )
    assert owner_role.status_code == 422
    stranger = client.put(
        PEOPLE, json={"email": "x@example.com", "role": "user", "by": "usr_nobody"}, headers=auth(cred)
    )
    assert stranger.status_code == 403
    # The account's owner looks after their own access.
    mine = client.delete(f"{PEOPLE}/{me}", params={"by": me}, headers=auth(cred))
    assert mine.status_code == 409
    assert client.put(PEOPLE, json={"email": "x@example.com", "role": "user", "by": me}).status_code == 401
