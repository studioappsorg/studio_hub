"""Iteration F1: contract 2 groundwork, History, signed-in devices and the User role."""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studiohub import apps, audit, db
from studiohub.config import Settings
from studiohub.db import connect, transaction
from tests.conftest import OWNER, CaptureMailer, accept_invite, sign_in

MAC_CHROME = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Safari/604.1"
)

CONTRACT_2 = {
    "slug": "ledger2",
    "name": "Ledger",
    "version": "0.11.0",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "bookkeeper", "name": "Bookkeeper"}],
    "default_role": "bookkeeper",
    "uses_settings": ["profile", "tax", "something-newer"],
    "events": [{"type": "invoice.paid", "summary": "Invoice {number} paid by {customer.name}", "feed": True}],
    "actions": [{"id": "invoice.create", "name": "Create an invoice", "returns": ["invoice_id"]}],
    "stats": [{"id": "owed", "label": "Owed to you", "format": "money", "roles": ["owner"]}],
    "search": True,
    "attention": True,
    "customer_paths": ["/portal/"],
    "a_field_from_the_future": {"kept": True},
}


@pytest.fixture
def credential(with_apps: dict[str, str], settings: Settings) -> dict[str, str]:
    conn = connect(settings.database_path)
    with transaction(conn):
        app_id = conn.execute("SELECT id FROM apps WHERE slug = 'mail'").fetchone()["id"]
        token = apps.new_credential(conn, app_id)
    conn.close()
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Contract 2


def test_contract_2_manifest_registers_with_its_declarations(
    client: TestClient, with_apps: dict[str, str], settings: Settings
) -> None:
    conn = connect(settings.database_path)
    with transaction(conn):
        app_id = apps.register(conn, apps.Manifest.model_validate(CONTRACT_2), "http://127.0.0.1:9003")
        apps.enable(conn, conn.execute("SELECT id FROM accounts").fetchone()["id"], app_id)
    conn.close()
    listed = {a["slug"]: a for a in client.get("/_hub/apps").json()["data"]}
    declares = listed["ledger2"]["declares"]
    assert listed["ledger2"]["contract"] == 2
    assert declares["events"][0]["type"] == "invoice.paid" and declares["events"][0]["feed"] is True
    assert declares["actions"][0]["id"] == "invoice.create"
    assert declares["stats"][0]["roles"] == ["owner"]
    assert declares["uses_settings"] == ["profile", "tax", "something-newer"]
    assert declares["search"] and declares["attention"] and declares["customer_paths"] == ["/portal/"]
    # A contract 1 app still loads, with nothing declared.
    assert listed["mail"]["contract"] == 1 and listed["mail"]["declares"]["events"] == []


def test_app_event_sent_twice_is_stored_once(
    client: TestClient, credential: dict[str, str], settings: Settings
) -> None:
    event = {
        "id": "evt-app-1",
        "type": "campaign.sent",
        "account": "acme-bakery",
        "occurred_at": "2026-12-05T10:42:00Z",
        "actor": {"type": "user", "email": "ada@example.com"},
        "data": {"name": "December news", "count": 1240},
    }
    for _ in range(2):
        assert client.post("/_hub/api/apps/mail/events", json=event, headers=credential).status_code == 204
    # The old shape still works.
    old = {"type": "started", "payload": {"version": "0.9.2"}}
    assert client.post("/_hub/api/apps/mail/events", json=old, headers=credential).status_code == 204
    conn = connect(settings.database_path)
    rows = conn.execute(
        "SELECT type, app_event_id, occurred_at, payload FROM events ORDER BY received_at"
    ).fetchall()
    version = conn.execute("SELECT version FROM apps WHERE slug = 'mail'").fetchone()[0]
    conn.close()
    assert [r["type"] for r in rows] == ["campaign.sent", "started"]
    assert rows[0]["app_event_id"] == "evt-app-1" and rows[0]["occurred_at"] == "2026-12-05T10:42:00Z"
    assert '"count": 1240' in rows[0]["payload"] and '"actor"' in rows[0]["payload"]
    assert version == "0.9.2"


def test_feed_text_fills_placeholders() -> None:
    from studiohub.api.app_api import feed_text

    data = {"number": "INV-0143", "customer": {"name": "Lee Catering"}}
    assert (
        feed_text("Invoice {number} paid by {customer.name}", data) == "Invoice INV-0143 paid by Lee Catering"
    )
    assert feed_text("{missing} and {customer}", data) == " and "


# ---------------------------------------------------------------------------
# The User role


def test_member_becomes_user_on_upgrade(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data", web_dir=tmp_path, run_jobs=False)
    settings.hub_dir.mkdir(parents=True)
    conn = sqlite3.connect(settings.database_path)
    conn.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT)"
    )
    for version, name, script in db._migrations():
        if version >= 8:
            break
        conn.executescript(script)
        conn.execute("INSERT INTO schema_migrations VALUES (?, ?, 'then')", (version, name))
    conn.execute(
        "INSERT INTO accounts (id, username, display_name, created_at) VALUES ('acc_1', 'a', 'A', 'x')"
    )
    for user, role in (("usr_1", "owner"), ("usr_2", "member"), ("usr_3", "admin")):
        conn.execute(
            "INSERT INTO users (id, account_id, email, created_at) VALUES (?, 'acc_1', ?, 'x')",
            (user, f"{user}@x"),
        )
        conn.execute("INSERT INTO account_roles VALUES (?, ?)", (user, role))
    conn.commit()
    conn.close()
    assert db.migrate(settings)  # 008 and later
    conn = connect(settings.database_path)
    roles = dict(conn.execute("SELECT user_id, role FROM account_roles").fetchall())
    assert roles == {"usr_1": "owner", "usr_2": "user", "usr_3": "admin"}
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO account_roles VALUES ('usr_1', 'member')")
    conn.close()


def test_invites_say_user_and_still_accept_member(client: TestClient, with_apps: dict[str, str]) -> None:
    default = client.post("/_hub/users", json={"email": "bo@example.com"}, headers=with_apps).json()
    old = client.post(
        "/_hub/users", json={"email": "cy@example.com", "role": "member"}, headers=with_apps
    ).json()
    assert default["role"] == "user" and old["role"] == "user"


# ---------------------------------------------------------------------------
# History


def history(client: TestClient, **params: str) -> list[dict[str, object]]:
    response = client.get("/_hub/history", params=params)
    assert response.status_code == 200, response.text
    data: list[dict[str, object]] = response.json()["data"]
    return data


def test_every_change_shows_on_history_with_the_right_person(
    client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer
) -> None:
    bo = client.post("/_hub/users", json={"email": "bo@example.com", "name": "Bo"}, headers=with_apps).json()
    client.put(f"/_hub/users/{bo['id']}/apps/mail", json={"role": "editor"}, headers=with_apps)
    client.put(f"/_hub/users/{bo['id']}/apps/mail", json={"role": "viewer"}, headers=with_apps)
    client.delete(f"/_hub/users/{bo['id']}/apps/mail", headers=with_apps)
    client.post("/_hub/backups", headers=with_apps)
    accept_invite(client, mailer, "bo@example.com", "bo's new password")
    client.cookies.clear()
    assert (
        client.post(
            "/_hub/login", json={"email": "ada@example.com", "password": "nope nope nope"}
        ).status_code
        == 401
    )
    headers = sign_in(client, OWNER["email"], OWNER["password"])
    client.patch(f"/_hub/users/{bo['id']}", json={"status": "suspended"}, headers=headers)

    entries = history(client)
    said = [(e["actor"]["name"], e["summary"]) for e in entries][::-1]  # type: ignore[index]
    assert said == [
        ("Ada Owner", "Set up the account and signed in"),
        ("Ada Owner", "Invited bo@example.com as User"),
        ("Ada Owner", "Bo can open MailStudio as Editor"),
        ("Ada Owner", "Bo can open MailStudio as Viewer"),
        ("Ada Owner", "Bo can no longer open MailStudio"),
        ("Ada Owner", "Backed up now"),
        ("Bo", "Accepted their invite and signed in"),
        ("Ada Owner", "Couldn't sign in as ada@example.com: wrong password"),
        ("Ada Owner", "Signed in"),
        ("Ada Owner", "Suspended Bo"),
    ]
    assert [e["summary"] for e in history(client, kind="access")][-1] == "Bo can open MailStudio as Editor"
    assert {e["kind"] for e in history(client, actor=bo["id"])} == {"sign-in"}

    # Paging: "before" carries on from the last entry shown.
    first = client.get("/_hub/history", params={"limit": "4"}).json()
    rest = client.get("/_hub/history", params={"before": first["next"]}).json()
    assert [e["id"] for e in first["data"] + rest["data"]] == [e["id"] for e in entries]


def test_history_is_for_owners_and_admins(
    client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer
) -> None:
    client.post("/_hub/users", json={"email": "bo@example.com"}, headers=with_apps)
    accept_invite(client, mailer, "bo@example.com", "bo's new password")
    assert client.get("/_hub/history").status_code == 403
    assert client.get("/_hub/history.csv").status_code == 403


def test_history_csv_opens_in_a_spreadsheet(client: TestClient, with_apps: dict[str, str]) -> None:
    client.post("/_hub/users", json={"email": "bo@example.com", "name": "=HYPERLINK(1)"}, headers=with_apps)
    client.patch("/_hub/me", json={"name": "=SUM(A1)"}, headers=with_apps)
    client.post("/_hub/backups", headers=with_apps)
    response = client.get("/_hub/history.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert 'filename="acme-bakery-history.csv"' in response.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(response.text.lstrip("﻿"))))
    assert rows[0] == ["When (UTC)", "Who", "Kind", "What happened", "Device", "IP address"]
    assert ["'=SUM(A1)", "Backed up now"] in [r[1:2] + r[3:4] for r in rows]  # a formula-like name is text
    assert history(client)[0]["summary"] == "Downloaded History"


def test_secrets_never_reach_history(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    conn = connect(settings.database_path)
    with transaction(conn):
        audit.record(
            conn, account_id=None, actor=audit.SYSTEM, kind="settings", action="x", summary="x",
            details={"host": "smtp.example.com", "password": "hunter2", "api_key": "k", "token": "t"},
        )  # fmt: skip
    row = conn.execute("SELECT details FROM audit WHERE action = 'x'").fetchone()
    conn.close()
    assert row["details"] == '{"host": "smtp.example.com"}'


def test_history_over_a_year_old_goes(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    conn = connect(settings.database_path)
    with transaction(conn):
        conn.execute("UPDATE audit SET at = '2020-01-01T00:00:00.000Z'")
        audit.record(conn, account_id=None, actor=audit.SYSTEM, kind="settings", action="new", summary="new")
        assert audit.trim(conn, datetime.now(UTC) + timedelta(days=1)) == 1
    assert [r[0] for r in conn.execute("SELECT action FROM audit")] == ["new"]
    conn.close()


# ---------------------------------------------------------------------------
# Signed-in devices


def test_devices_list_and_ending_one_signs_it_out(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    phone = TestClient(client.app, headers={"user-agent": IPHONE})
    login = phone.post("/_hub/login", json={"email": OWNER["email"], "password": OWNER["password"]})
    phone_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
    devices = client.get("/_hub/me/sessions").json()["data"]
    assert len(devices) == 2
    this = next(d for d in devices if d["current"])
    other = next(d for d in devices if not d["current"])
    assert other["device"] == "Safari on iPhone"
    assert client.delete(f"/_hub/me/sessions/{this['id']}", headers=owner).status_code == 409  # use Sign out

    assert client.delete(f"/_hub/me/sessions/{other['id']}", headers=owner).status_code == 204
    assert phone.get("/_hub/me/apps", headers=phone_headers).status_code == 401
    assert [d["current"] for d in client.get("/_hub/me/sessions").json()["data"]] == [True]
    assert history(client)[0]["summary"] == "Signed out Safari on iPhone"


def test_end_every_other_device(client: TestClient, owner: dict[str, str]) -> None:
    for _ in range(2):
        TestClient(client.app).post(
            "/_hub/login", json={"email": OWNER["email"], "password": OWNER["password"]}
        )
    assert len(client.get("/_hub/me/sessions").json()["data"]) == 3
    assert client.post("/_hub/me/sessions/end-others", headers=owner).status_code == 204
    assert len(client.get("/_hub/me/sessions").json()["data"]) == 1
    assert client.get("/_hub/me/apps").status_code == 200  # this one carries on


def test_admins_see_and_end_someones_sessions(
    client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer
) -> None:
    bo = client.post("/_hub/users", json={"email": "bo@example.com", "name": "Bo"}, headers=with_apps).json()
    bo_client = TestClient(client.app, headers={"user-agent": MAC_CHROME})
    bo_headers = accept_invite(bo_client, mailer, "bo@example.com", "bo's new password")
    listed = client.get(f"/_hub/users/{bo['id']}/sessions").json()["data"]
    assert [d["device"] for d in listed] == ["Chrome on Mac"]
    assert (
        client.delete(f"/_hub/users/{bo['id']}/sessions/{listed[0]['id']}", headers=with_apps).status_code
        == 204
    )
    assert bo_client.get("/_hub/me/apps", headers=bo_headers).status_code == 401
    assert history(client)[0]["summary"] == "Signed Bo out of Chrome on Mac"
    # Bo can't do the same to the owner.
    owner_id = client.get("/_hub/session").json()["user"]["id"]
    bo_headers = sign_in(bo_client, "bo@example.com", "bo's new password")
    assert bo_client.get(f"/_hub/users/{owner_id}/sessions", headers=bo_headers).status_code == 403


def test_new_device_email(client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer) -> None:
    def log_in(user_agent: str, email: str = OWNER["email"], password: str = OWNER["password"]) -> None:
        response = TestClient(client.app, headers={"user-agent": user_agent}).post(
            "/_hub/login", json={"email": email, "password": password}
        )
        assert response.status_code == 200

    def new_device_emails() -> list[str]:
        return [m.to for m in mailer.sent if m.subject.startswith("New sign-in")]

    log_in("testclient")  # the browser the account was set up in: known
    assert new_device_emails() == []
    log_in(IPHONE)
    assert new_device_emails() == ["ada@example.com"]
    assert "Safari on iPhone" in mailer.sent[-1].text and "/me" in mailer.sent[-1].text
    log_in(IPHONE)  # known now
    assert new_device_emails() == ["ada@example.com"]

    # Off by default for users; on when they choose.
    client.post("/_hub/users", json={"email": "bo@example.com"}, headers=with_apps)
    accept_invite(client, mailer, "bo@example.com", "bo's new password")
    log_in(IPHONE, "bo@example.com", "bo's new password")
    assert new_device_emails() == ["ada@example.com"]
    bo = sign_in(client, "bo@example.com", "bo's new password")
    assert client.get("/_hub/me/sessions").json()["new_device_email"] is False
    client.put("/_hub/me/new-device-email", json={"on": True}, headers=bo)
    log_in(MAC_CHROME, "bo@example.com", "bo's new password")
    assert new_device_emails() == ["ada@example.com", "bo@example.com"]


def test_describe_device() -> None:
    from studiohub.accounts import describe_device

    assert describe_device(MAC_CHROME) == "Chrome on Mac"
    assert describe_device(IPHONE) == "Safari on iPhone"
    edge = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 Edg/131.0"
    assert describe_device(edge) == "Edge on Windows"
    assert describe_device("") == "Unknown browser"
