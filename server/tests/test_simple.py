"""0.9: one mail server for everything, and people's names and emails set by the owner."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from studiohub import business
from studiohub.config import Settings
from studiohub.db import connect

from .conftest import CaptureMailer, accept_invite

MAIL = {
    "host": "smtp.example.com",
    "username": "acme",
    "password": "pw",
    "mail_from": "Acme <hello@example.com>",
    "reply_to": "replies@example.com",
    "send_test_to": "ada@example.com",
}


class Works:
    def __init__(self, settings: Settings) -> None: ...

    def send(self, email: Any) -> None: ...


def test_one_mail_server_for_everything(
    client: TestClient, with_apps: dict[str, str], settings: Settings
) -> None:
    client.app.state.smtp_factory = Works  # type: ignore[attr-defined]
    conn = connect(settings.database_path)
    account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
    other = {"method": "smtp", "from_email": "old@example.com", "smtp": {"host": "old.example.com"}}
    client.put("/_hub/account/settings/sending", json=other, headers=with_apps)
    conn.execute("UPDATE account_apps SET own_sending = 1")
    conn.commit()
    mail = client.get("/_hub/server/settings", headers=with_apps).json()["mail"]
    assert mail["apps_use"] == "old.example.com"
    assert mail["host"] == "old.example.com"  # none set for the server: start from the apps'
    assert "password" not in mail

    assert client.put("/_hub/server/settings/mail", json=MAIL, headers=with_apps).status_code == 200
    sending = business.section(conn, account, "sending")
    assert (sending.method, sending.smtp.host, sending.smtp.password) == ("smtp", "smtp.example.com", "pw")
    assert (sending.from_name, str(sending.from_email)) == ("Acme", "hello@example.com")
    assert str(sending.reply_to) == "replies@example.com"
    assert not conn.execute("SELECT 1 FROM account_apps WHERE own_sending = 1").fetchone()
    assert "STUDIOHUB_SMTP_HOST=smtp.example.com" in settings.settings_file.read_text()


def test_bulk_email_has_its_own_server_and_address(
    client: TestClient, with_apps: dict[str, str], settings: Settings
) -> None:
    tried: list[Settings] = []

    class Tries(Works):
        def __init__(self, settings: Settings) -> None:
            tried.append(settings)

    client.app.state.smtp_factory = Tries  # type: ignore[attr-defined]
    server = {"host": "bulk.example.com", "username": "b", "password": "bulk-pw"}
    body = {"from_name": "Acme News", "from_email": "news@example.com", "smtp": server,
            "send_test_to": "ada@example.com"}  # fmt: skip
    url = "/_hub/server/settings/bulk"
    same = {"send_test_to": "ada@example.com", "from_email": "news@example.com"}
    assert client.put(url, json=same, headers=with_apps).status_code == 409  # no mail server at all yet
    assert client.put(url, json=body, headers=with_apps).status_code == 200
    assert tried[-1].smtp_host == "bulk.example.com" and tried[-1].smtp_password == "bulk-pw"
    assert tried[-1].mail_from == "Acme News <news@example.com>"

    view = client.get("/_hub/server/settings", headers=with_apps)
    assert view.json()["bulk"]["password_set"] and "bulk-pw" not in view.text
    assert "bulk-pw" not in client.get("/_hub/account/settings", headers=with_apps).text

    # Only Campaign is told, beside its settings; saving again keeps the password.
    del server["password"]
    assert client.put(url, json=body, headers=with_apps).status_code == 200
    conn = connect(settings.database_path)
    account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
    found = {a["slug"]: business.document(conn, account, a) for a in conn.execute("SELECT * FROM apps")}
    assert found["mail"]["bulk"]["smtp"]["password"] == "bulk-pw"
    assert found["mail"]["bulk"]["from_email"] == "news@example.com"
    assert "bulk" not in found["ledger"]
    assert "bulk-pw" not in str(found["mail"]["settings"])


def test_bulk_email_that_does_not_send_is_not_saved(client: TestClient, owner: dict[str, str]) -> None:
    class Fails(Works):
        def send(self, email: Any) -> None:
            raise OSError("refused")

    client.app.state.smtp_factory = Fails  # type: ignore[attr-defined]
    body = {"from_email": "news@example.com", "smtp": {"host": "x.example.com"},
            "send_test_to": "ada@example.com"}  # fmt: skip
    assert client.put("/_hub/server/settings/bulk", json=body, headers=owner).status_code == 422
    assert client.get("/_hub/server/settings", headers=owner).json()["bulk"]["smtp"] is None


def test_a_bad_from_address_saves_nothing(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    client.app.state.smtp_factory = Works  # type: ignore[attr-defined]
    bad = client.put(
        "/_hub/server/settings/mail", json={**MAIL, "mail_from": "Acme <nonsense>"}, headers=owner
    )
    assert bad.status_code == 422
    assert not settings.settings_file.exists()


def _add(client: TestClient, headers: dict[str, str], email: str, role: str = "user") -> str:
    body = {"email": email, "name": "Sam", "role": role}
    return str(client.post("/_hub/users", json=body, headers=headers).json()["id"])


def test_the_owner_changes_a_persons_email(
    client: TestClient, owner: dict[str, str], mailer: CaptureMailer
) -> None:
    sam = _add(client, owner, "wrong@example.com")
    old_link = mailer.sent[-1].text
    mailer.sent.clear()
    changed = client.patch(f"/_hub/users/{sam}", json={"email": "Sam@Example.com"}, headers=owner)
    assert changed.json()["email"] == "sam@example.com"
    assert [m.to for m in mailer.sent] == ["wrong@example.com", "sam@example.com"]  # told, and invited again
    assert mailer.sent[1].text != old_link
    _add(client, owner, "jo@example.com")
    taken = client.patch(f"/_hub/users/{sam}", json={"email": "jo@example.com"}, headers=owner)
    assert taken.status_code == 409


def test_an_owner_needs_their_password_to_change_their_own(client: TestClient, owner: dict[str, str]) -> None:
    me = client.get("/_hub/session").json()["user"]
    body = {"name": me["name"], "email": "new@example.com"}
    assert client.patch("/_hub/me", json=body, headers=owner).status_code == 422
    wrong = {**body, "current_password": "not my password"}
    assert client.patch("/_hub/me", json=wrong, headers=owner).status_code == 422
    assert client.patch("/_hub/me", json={"name": "Ada L"}, headers=owner).json()["email"] == me["email"]


def test_an_owner_changes_their_own_email(client: TestClient, owner: dict[str, str]) -> None:
    body = {"name": "Ada", "email": "new@example.com", "current_password": "correct horse battery"}
    assert client.patch("/_hub/me", json=body, headers=owner).json()["email"] == "new@example.com"


def test_only_owners_change_emails(client: TestClient, owner: dict[str, str], mailer: CaptureMailer) -> None:
    sam = _add(client, owner, "sam@example.com")
    _add(client, owner, "cy@example.com", "admin")
    admin = accept_invite(client, mailer, "cy@example.com", "cy's new password")
    theirs = client.patch(f"/_hub/users/{sam}", json={"email": "x@example.com"}, headers=admin)
    own = {"name": "Cy", "email": "x@example.com", "current_password": "cy's new password"}
    assert theirs.status_code == 403
    assert client.patch("/_hub/me", json=own, headers=admin).status_code == 403


def test_long_lists_come_a_page_at_a_time(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    for n in range(5):
        client.patch("/_hub/me", json={"name": f"Ada {n}"}, headers=owner)
    every = client.get("/_hub/history", params={"kind": "people"}).json()
    part = client.get("/_hub/history", params={"kind": "people", "limit": "2", "offset": "2"}).json()
    assert part["total"] == len(every["data"]) == 5
    assert part["data"] == every["data"][2:4]

    conn = connect(settings.database_path)
    account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
    for n in range(5):
        conn.execute(
            "INSERT INTO mail_log (id, account_id, to_addr, subject, message, next_attempt_at, created_at,"
            " status) VALUES (?, ?, 'x@example.com', ?, '{}', '', ?, 'sent')",
            (f"mail_{n}", account, f"No. {n}", f"2026-12-0{n + 1}"),
        )
    conn.commit()
    log = client.get("/_hub/account/sending/log", params={"limit": "2", "offset": "4"}).json()
    assert (log["total"], [m["subject"] for m in log["data"]]) == (5, ["No. 0"])
    failed = client.get("/_hub/account/sending/log", params={"status": "failed"}).json()
    assert failed == {"data": [], "total": 0}
