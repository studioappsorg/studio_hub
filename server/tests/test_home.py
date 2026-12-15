"""The left panel: what needs doing, and the owner's setup checklist (iteration F0)."""

from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient

from studiohub.config import Settings
from studiohub.db import connect, now, transaction
from studiohub.ids import new_id
from tests.conftest import OWNER, CaptureMailer, accept_invite, sign_in


def attention(client: TestClient) -> dict[str, list[dict[str, object]]]:
    response = client.get("/_hub/me/attention")
    assert response.status_code == 200, response.text
    body: dict[str, list[dict[str, object]]] = response.json()
    return body


def keys(client: TestClient) -> list[object]:
    return [i["key"] for i in attention(client)["items"]]


def test_new_owner_sees_the_checklist_and_nothing_wrong(client: TestClient, owner: dict[str, str]) -> None:
    body = attention(client)
    assert body["items"] == []
    steps = {s["key"]: s["done"] for s in body["checklist"]}
    assert steps == {
        "business": False, "email": False,
        "first-app": False, "team": False, "backups": False,
    }  # fmt: skip
    assert all(str(s["href"]).startswith("/") for s in body["checklist"])


def test_items_for_owners_and_admins(
    client: TestClient, with_apps: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    # An account with apps and no backup yet.
    assert keys(client) == ["no-backup"]

    # An invite nobody accepted for over a week, and someone asking for help signing in.
    client.post("/_hub/users", json={"email": "cy@example.com"}, headers=with_apps)
    client.post("/_hub/users", json={"email": "bo@example.com", "role": "admin"}, headers=with_apps)
    accept_invite(client, mailer, "bo@example.com", "bo's new password")
    client.cookies.clear()
    client.post("/_hub/recovery", json={"email": "bo@example.com"})
    conn = connect(settings.database_path)
    with transaction(conn):
        old = "2020-01-01T00:00:00.000Z"
        conn.execute("UPDATE users SET created_at = ? WHERE email = ?", (old, "cy@example.com"))
        account, app = conn.execute("SELECT account_id, app_id FROM account_apps LIMIT 1").fetchone()
        conn.execute(
            "INSERT INTO jobs (id, type, app_id, account_id, status, next_attempt_at, created_at)"
            " VALUES (?, 'sync', ?, ?, 'failed', ?, ?)",
            (new_id("job"), app, account, now(), now()),
        )
    conn.close()

    headers = sign_in(client, OWNER["email"], OWNER["password"])
    body = attention(client)
    expected = ["apps-not-taking-changes", "recovery", "no-backup", "invites"]
    assert [i["key"] for i in body["items"]] == expected
    assert [i["tone"] for i in body["items"]] == ["danger", "warning", "warning", "accent"]
    assert body["items"][1]["title"] == "1 person needs help signing in"
    assert body["items"][3]["title"] == "1 invite hasn't been accepted"

    # A backup clears its item; the checklist's done steps follow.
    assert client.post("/_hub/backups", headers=headers).status_code == 201
    body = attention(client)
    assert "no-backup" not in [i["key"] for i in body["items"]]
    steps = {s["key"]: s["done"] for s in body["checklist"]}
    assert steps == {
        "business": False, "email": False,
        "first-app": True, "connect": False, "team": True, "backups": True,
    }  # fmt: skip


def test_members_see_no_hub_items(
    client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer
) -> None:
    client.post("/_hub/users", json={"email": "bo@example.com"}, headers=with_apps)
    accept_invite(client, mailer, "bo@example.com", "bo's new password")
    assert attention(client) == {"items": [], "checklist": []}


def test_checklist_goes_once_everything_is_done(
    client: TestClient, with_apps: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    app = client.app
    app.state.settings = replace(settings, smtp_host="smtp.example.com")  # type: ignore[attr-defined]
    client.post("/_hub/users", json={"email": "bo@example.com"}, headers=with_apps)
    client.post("/_hub/backups", headers=with_apps)
    client.put("/_hub/account/settings/profile", json={"business_name": "Acme"}, headers=with_apps)
    assert [s["key"] for s in attention(client)["checklist"] if not s["done"]] == ["connect"]
    conn = connect(settings.database_path)
    with transaction(conn):  # an automation joins two apps
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        conn.execute(
            "INSERT INTO automations (id, account_id, name, trigger_app, trigger_event, created_at,"
            " updated_at)"
            " VALUES (?, ?, 'x', 'a', 'b', ?, ?)",
            (new_id("automation"), account, now(), now()),
        )
    conn.close()
    assert attention(client)["checklist"] == []


def test_signed_out_gets_401(client: TestClient, owner: dict[str, str]) -> None:
    client.cookies.clear()
    assert client.get("/_hub/me/attention").status_code == 401


def test_session_names_the_owner_to_ask(
    client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer
) -> None:
    """Screens say who to ask about things only the owner can change ("Ask Ada Owner.")."""
    assert client.get("/_hub/session").json()["owner_name"] == "Ada Owner"
    client.post("/_hub/users", json={"email": "bo@example.com"}, headers=with_apps)
    accept_invite(client, mailer, "bo@example.com", "bo's new password")
    assert client.get("/_hub/session").json()["owner_name"] == "Ada Owner"
    client.cookies.clear()
    assert "owner_name" not in client.get("/_hub/session").json()  # never shown signed out
