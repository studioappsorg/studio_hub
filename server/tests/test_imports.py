"""Iteration 7: an app's own logins move over to StudioHub."""

from __future__ import annotations

from fastapi.testclient import TestClient

from studiohub import jobs
from studiohub.config import Settings
from studiohub.db import connect
from tests.conftest import CaptureMailer
from tests.test_sync import FakeApp

LOCAL = [
    {"id": "usr_L1", "email": "Cam@Example.com", "name": "Cam", "role": "owner"},
    {"id": "usr_L2", "email": "dee@example.com", "name": "Dee", "role": "nonsense"},
    {"id": "usr_L3", "email": "ada@example.com", "name": "Ada (old login)", "role": "owner"},
]


def test_done_when_local_logins_move_over(
    client: TestClient, with_apps: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    """A MailStudio with three local logins is imported: all three get links, and their old
    logins are deleted as they choose StudioHub passwords."""
    fake = FakeApp(client)
    fake.local_users = LOCAL
    runner = jobs.JobRunner(settings, fake, mailer=mailer)
    runner.tick()  # provision, then import

    users = {u["email"]: u for u in client.get("/_hub/users").json()["data"]}
    assert users["cam@example.com"]["status"] == "invited"
    assert users["cam@example.com"]["grants"] == {"mail": "owner"}
    assert users["dee@example.com"]["grants"] == {"mail": "viewer"}  # unknown role: the app's default
    assert users["cam@example.com"]["moved_from"] == ["MailStudio"]
    # Ada already signs in with StudioHub: merged, given access, nothing to email her about.
    assert users["ada@example.com"]["grants"] == {"mail": "owner"}
    assert users["ada@example.com"]["moved_from"] == []

    subjects = [(e.to, e.subject) for e in mailer.sent]
    assert ("cam@example.com", "MailStudio now signs in with Studio Apps") in subjects
    assert ("dee@example.com", "MailStudio now signs in with Studio Apps") in subjects
    notice = next(e for e in mailer.sent if e.to == "ada@example.com")
    assert notice.subject == "3 MailStudio logins moved to Studio Apps"
    assert "Cam <cam@example.com>" in notice.text

    runner.tick()  # Ada's old login goes at once; she's also sent to the app
    calls = fake.take()
    assert ("DELETE", "/_studio/accounts/acme-bakery/local-users/usr_L3", None) in calls

    # Cam chooses a password: their old login goes, then they're added to MailStudio.
    client.cookies.clear()
    token = mailer.last_link("cam@example.com").rsplit("/", 1)[1]
    assert client.post(f"/_hub/links/{token}", json={"password": "cam's new password"}).status_code == 200
    runner.tick()
    paths = [(m, p) for m, p, _ in fake.take()]
    delete = ("DELETE", "/_studio/accounts/acme-bakery/local-users/usr_L1")
    put = ("PUT", f"/_studio/accounts/acme-bakery/users/{users['cam@example.com']['id']}")
    assert delete in paths and put in paths and paths.index(delete) < paths.index(put)

    conn = connect(settings.database_path)
    rows = {r["local_user_id"]: r for r in conn.execute("SELECT * FROM local_imports")}
    assert rows["usr_L1"]["local_deleted_at"] and rows["usr_L3"]["local_deleted_at"]
    assert rows["usr_L2"]["password_set_at"] is None and rows["usr_L2"]["local_deleted_at"] is None
    conn.close()


def test_importing_twice_changes_nothing(
    client: TestClient, with_apps: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    fake = FakeApp(client)
    fake.local_users = LOCAL[:1]
    runner = jobs.JobRunner(settings, fake, mailer=mailer)
    runner.tick()
    sent = len(mailer.sent)
    conn = connect(settings.database_path)
    from studiohub.db import transaction

    with transaction(conn):
        app_id = conn.execute("SELECT id FROM apps WHERE slug = 'mail'").fetchone()["id"]
        account_id = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        jobs.enqueue(conn, "import_local", app_id, account_id)
    conn.close()
    runner.tick()
    assert len(mailer.sent) == sent
    assert len(client.get("/_hub/users").json()["data"]) == 2
