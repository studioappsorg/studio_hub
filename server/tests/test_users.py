from __future__ import annotations

from fastapi.testclient import TestClient

from studiohub import apps
from studiohub.config import Settings
from studiohub.db import connect, transaction
from tests.conftest import OWNER, CaptureMailer, accept_invite, sign_in


def invite(client: TestClient, headers: dict[str, str], email: str, **extra: object) -> dict[str, object]:
    response = client.post("/_hub/users", json={"email": email, **extra}, headers=headers)
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def test_done_when_member_sees_only_granted_apps(
    client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer
) -> None:
    """Iteration 2's test: invite a member, they set a password from the email and
    see only the apps granted to them."""
    user = invite(client, with_apps, "bo@example.com", name="Bo", grants=[{"app": "mail", "role": "editor"}])
    assert user["status"] == "invited" and user["grants"] == {"mail": "editor"}
    assert mailer.sent[-1].subject == "Ada Owner invited you to Acme Bakery"

    client.cookies.clear()
    token = mailer.last_link("bo@example.com").rsplit("/", 1)[1]
    link = client.get(f"/_hub/links/{token}").json()
    assert link == {"purpose": "invite", "email": "bo@example.com", "name": "Bo", "account": "Acme Bakery"}

    response = client.post(f"/_hub/links/{token}", json={"password": "bo's new password"})
    assert response.status_code == 200
    assert response.json()["user"]["status"] == "active"
    tiles = client.get("/_hub/me/apps").json()["data"]
    assert tiles == [{"slug": "mail", "name": "MailStudio", "path": "/mail/", "icon": None, "role": "Editor"}]

    # The link worked once.
    assert client.get(f"/_hub/links/{token}").status_code == 410
    assert client.post(f"/_hub/links/{token}", json={"password": "another password"}).status_code == 410


def test_members_cant_manage_users(
    client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer
) -> None:
    invite(client, with_apps, "bo@example.com")
    accept_invite(client, mailer, "bo@example.com", "bo's new password")
    assert client.get("/_hub/users").status_code == 403
    assert client.get("/_hub/apps").status_code == 403


def test_only_owner_manages_admins(
    client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer
) -> None:
    cy = invite(client, with_apps, "cy@example.com", role="admin")
    dee = invite(client, with_apps, "dee@example.com", role="member")
    admin = accept_invite(client, mailer, "cy@example.com", "cy's new password")

    assert (
        client.post(
            "/_hub/users", json={"email": "e@example.com", "role": "admin"}, headers=admin
        ).status_code
        == 403
    )
    assert client.post("/_hub/users", json={"email": "e@example.com"}, headers=admin).status_code == 201
    assert client.patch(f"/_hub/users/{dee['id']}", json={"role": "admin"}, headers=admin).status_code == 403
    assert client.patch(f"/_hub/users/{dee['id']}", json={"name": "Dee"}, headers=admin).status_code == 200
    # Nobody changes themselves or the owner here.
    assert client.patch(f"/_hub/users/{cy['id']}", json={"name": "x"}, headers=admin).status_code == 403
    owner_id = client.get("/_hub/session").json()["user"]["id"]
    users = client.get("/_hub/users", headers=admin).json()["data"]
    owner_row = next(u for u in users if u["role"] == "owner")
    assert owner_row["id"] != owner_id
    assert client.delete(f"/_hub/users/{owner_row['id']}", headers=admin).status_code == 403


def test_grants_follow_manifest_roles(client: TestClient, with_apps: dict[str, str]) -> None:
    bo = invite(client, with_apps, "bo@example.com")
    url = f"/_hub/users/{bo['id']}/apps"
    assert client.put(f"{url}/mail", json={"role": "boss"}, headers=with_apps).status_code == 422
    assert client.put(f"{url}/nope", json={"role": "owner"}, headers=with_apps).status_code == 422
    assert client.put(f"{url}/ledger", json={"role": "user"}, headers=with_apps).json()["grants"] == {
        "ledger": "user"
    }
    assert client.put(f"{url}/mail", json={"role": "viewer"}, headers=with_apps).status_code == 200
    assert client.delete(f"{url}/ledger", headers=with_apps).status_code == 204
    assert client.get(f"/_hub/users/{bo['id']}").json()["grants"] == {"mail": "viewer"}

    apps_list = client.get("/_hub/apps").json()["data"]
    assert [a["slug"] for a in apps_list] == ["ledger", "mail"]
    assert [r["id"] for r in apps_list[1]["roles"]] == ["owner", "editor", "viewer"]


def test_new_app_version_dropping_a_role_keeps_access(
    client: TestClient, with_apps: dict[str, str], settings: Settings
) -> None:
    bo = invite(client, with_apps, "bo@example.com", grants=[{"app": "mail", "role": "editor"}])
    conn = connect(settings.database_path)
    with transaction(conn):
        apps.register(
            conn,
            apps.Manifest.model_validate(
                {
                    "slug": "mail",
                    "name": "MailStudio",
                    "roles": [{"id": "owner", "name": "Owner"}, {"id": "viewer", "name": "Viewer"}],
                    "default_role": "viewer",
                }
            ),
            "http://127.0.0.1:9001",
        )
    conn.close()
    assert client.get(f"/_hub/users/{bo['id']}").json()["grants"] == {"mail": "viewer"}


def test_suspend_ends_sessions_and_blocks_sign_in(
    client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer
) -> None:
    bo = invite(client, with_apps, "bo@example.com")
    member = accept_invite(client, mailer, "bo@example.com", "bo's new password")
    assert client.get("/_hub/me/apps").status_code == 200
    bo_cookies = dict(client.cookies)

    owner = sign_in(client, OWNER["email"], OWNER["password"])
    assert (
        client.patch(f"/_hub/users/{bo['id']}", json={"status": "suspended"}, headers=owner).status_code
        == 200
    )

    client.cookies.clear()
    client.cookies.update(bo_cookies)
    assert client.get("/_hub/me/apps", headers=member).status_code == 401
    client.cookies.clear()
    assert (
        client.post(
            "/_hub/login", json={"email": "bo@example.com", "password": "bo's new password"}
        ).status_code
        == 401
    )


def test_cant_suspend_someone_still_invited(client: TestClient, with_apps: dict[str, str]) -> None:
    bo = invite(client, with_apps, "bo@example.com")
    assert (
        client.patch(f"/_hub/users/{bo['id']}", json={"status": "suspended"}, headers=with_apps).status_code
        == 409
    )


def test_remove_and_resend(client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer) -> None:
    bo = invite(client, with_apps, "bo@example.com")
    first = mailer.last_link("bo@example.com")
    assert client.post(f"/_hub/users/{bo['id']}/invite", headers=with_apps).status_code == 204
    second = mailer.last_link("bo@example.com")
    assert first != second
    # The earlier link stops working once a new one is sent.
    assert client.get(f"/_hub{first.replace('/invite/', '/links/')}").status_code == 410
    assert client.post("/_hub/users", json={"email": "BO@example.com"}, headers=with_apps).status_code == 409
    assert client.delete(f"/_hub/users/{bo['id']}", headers=with_apps).status_code == 204
    assert client.get(f"/_hub/users/{bo['id']}").status_code == 404


def test_forgot_password(client: TestClient, owner: dict[str, str], mailer: CaptureMailer) -> None:
    client.post("/_hub/logout", headers=owner)
    assert client.post("/_hub/password/forgot", json={"email": "nobody@example.com"}).status_code == 204
    assert mailer.sent == []
    assert client.post("/_hub/password/forgot", json={"email": "ada@example.com"}).status_code == 204
    link = mailer.last_link("ada@example.com")
    assert link.startswith("/reset/")
    token = link.rsplit("/", 1)[1]
    assert client.get(f"/_hub/links/{token}").json()["purpose"] == "reset"
    assert client.post(f"/_hub/links/{token}", json={"password": "short"}).status_code == 422
    assert client.post(f"/_hub/links/{token}", json={"password": "a brand new password"}).status_code == 200
    sign_in(client, "ada@example.com", "a brand new password")


def test_forgot_password_is_throttled(
    client: TestClient, owner: dict[str, str], mailer: CaptureMailer
) -> None:
    for _ in range(8):
        client.post("/_hub/password/forgot", json={"email": "ada@example.com"})
    assert len(mailer.sent) == 5


def test_assisted_recovery(client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer) -> None:
    invite(client, with_apps, "bo@example.com")
    accept_invite(client, mailer, "bo@example.com", "bo's new password")
    client.cookies.clear()
    assert client.post("/_hub/recovery", json={"email": "bo@example.com"}).status_code == 204
    assert client.post("/_hub/recovery", json={"email": "bo@example.com"}).status_code == 204  # still one
    assert client.post("/_hub/recovery", json={"email": "ghost@example.com"}).status_code == 204

    owner = sign_in(client, OWNER["email"], OWNER["password"])
    pending = client.get("/_hub/recovery-requests").json()["data"]
    assert [p["email"] for p in pending] == ["bo@example.com"]
    link = client.post(f"/_hub/recovery-requests/{pending[0]['id']}/approve", headers=owner).json()["link"]
    assert "/reset/" in link
    assert client.get("/_hub/recovery-requests").json()["data"] == []

    client.cookies.clear()
    token = link.rsplit("/", 1)[1]
    response = client.post(f"/_hub/links/{token}", json={"password": "bo got back in"})
    assert response.status_code == 200 and response.json()["user"]["email"] == "bo@example.com"


def test_owner_recovery_needs_the_server(client: TestClient, owner: dict[str, str]) -> None:
    client.post("/_hub/logout", headers=owner)
    client.post("/_hub/recovery", json={"email": "ada@example.com"})
    headers = sign_in(client, OWNER["email"], OWNER["password"])
    pending = client.get("/_hub/recovery-requests").json()["data"]
    assert (
        client.post(f"/_hub/recovery-requests/{pending[0]['id']}/approve", headers=headers).status_code == 403
    )


def test_sign_out_everywhere(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    sign_in(client, OWNER["email"], OWNER["password"])  # a second session
    conn = connect(settings.database_path)
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 2
    headers = {"X-CSRF-Token": client.get("/_hub/session").json()["csrf_token"]}
    assert client.post("/_hub/me/sign-out-everywhere", headers=headers).status_code == 204
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    conn.close()


def test_change_password_ends_other_sessions(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    other = dict(client.cookies)
    headers = sign_in(client, OWNER["email"], OWNER["password"])
    body = {"current_password": OWNER["password"], "new_password": "an even better one"}
    assert (
        client.post(
            "/_hub/me/password", json={**body, "current_password": "wrong"}, headers=headers
        ).status_code
        == 422
    )
    assert client.post("/_hub/me/password", json=body, headers=headers).status_code == 204
    assert client.get("/_hub/me/apps").status_code == 200
    client.cookies.clear()
    client.cookies.update(other)
    assert client.get("/_hub/me/apps").status_code == 401


def test_manifest_rules() -> None:
    good = {"slug": "mail", "name": "M", "roles": [{"id": "a", "name": "A"}], "default_role": "a"}
    apps.Manifest.model_validate(good)
    for bad in (
        {**good, "slug": "account"},
        {**good, "slug": "Mail"},
        {**good, "default_role": "b"},
        {**good, "roles": []},
    ):
        try:
            apps.Manifest.model_validate(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")
