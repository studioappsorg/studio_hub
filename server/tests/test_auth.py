from __future__ import annotations

from fastapi.testclient import TestClient

from studiohub.config import Settings
from studiohub.db import connect
from tests.conftest import OWNER


def test_setup_required_at_first(client: TestClient) -> None:
    body = client.get("/_hub/session").json()
    assert body == {
        "mode": "self-hosted",
        "signup": False,
        "setup_required": True,
        "account": None,
        "user": None,
        "csrf_token": None,
    }


def test_setup_creates_account_owner_and_session(client: TestClient, settings: Settings) -> None:
    response = client.post("/_hub/setup", json=OWNER)
    assert response.status_code == 200
    body = response.json()
    assert body["account"]["username"] == "acme-bakery"
    assert body["account"]["display_name"] == "Acme Bakery"
    assert body["user"]["email"] == "ada@example.com"
    assert body["user"]["role"] == "owner"
    assert body["csrf_token"]

    cookie = response.headers["set-cookie"].lower()
    assert "studio_session=" in cookie and "httponly" in cookie and "samesite=lax" in cookie
    assert "domain=" not in cookie  # host-only

    session = client.get("/_hub/session").json()
    assert session["setup_required"] is False
    assert session["user"]["email"] == "ada@example.com"

    conn = connect(settings.database_path)
    stored = conn.execute("SELECT password_hash FROM users").fetchone()[0]
    assert stored.startswith("scrypt$") and "correct horse" not in stored
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
    conn.close()


def test_setup_only_once(client: TestClient, owner: dict[str, str]) -> None:
    response = client.post("/_hub/setup", json={**OWNER, "username": "another"})
    assert response.status_code == 409


def test_setup_rejects_bad_username_and_weak_password(client: TestClient) -> None:
    assert (
        client.post("/_hub/setup", json={**OWNER, "username": "www"}).json()["type"].endswith("bad-username")
    )
    assert client.post("/_hub/setup", json={**OWNER, "username": "a--b"}).status_code == 422
    weak = client.post("/_hub/setup", json={**OWNER, "password": "short"})
    assert weak.status_code == 422 and weak.json()["type"].endswith("weak-password")
    assert client.get("/_hub/session").json()["setup_required"] is True


def test_logout_needs_csrf_token(client: TestClient, owner: dict[str, str]) -> None:
    assert client.post("/_hub/logout").status_code == 403
    assert client.post("/_hub/logout", headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert client.post("/_hub/logout", headers=owner).status_code == 204
    assert client.get("/_hub/session").json()["user"] is None
    assert client.get("/_hub/me/apps").status_code == 401


def test_sign_out_sign_back_in(client: TestClient, owner: dict[str, str]) -> None:
    client.post("/_hub/logout", headers=owner)
    response = client.post("/_hub/login", json={"email": "ADA@example.com ", "password": OWNER["password"]})
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "owner"
    assert client.get("/_hub/me/apps").json() == {"data": []}


def test_wrong_password_is_rate_limited(client: TestClient, owner: dict[str, str]) -> None:
    client.post("/_hub/logout", headers=owner)
    for _ in range(10):
        response = client.post("/_hub/login", json={"email": "ada@example.com", "password": "nope nope nope"})
        assert response.status_code == 401
    blocked = client.post("/_hub/login", json={"email": "ada@example.com", "password": OWNER["password"]})
    assert blocked.status_code == 429


def test_unknown_email_and_wrong_password_look_the_same(client: TestClient, owner: dict[str, str]) -> None:
    client.post("/_hub/logout", headers=owner)
    a = client.post("/_hub/login", json={"email": "nobody@example.com", "password": "whatever123"})
    b = client.post("/_hub/login", json={"email": "ada@example.com", "password": "whatever123"})
    assert a.status_code == b.status_code == 401
    assert a.json()["title"] == b.json()["title"]


def test_idle_session_ends(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    conn = connect(settings.database_path)
    conn.execute("UPDATE sessions SET expires_at = '2000-01-01T00:00:00.000Z'")
    conn.close()
    assert client.get("/_hub/session").json()["user"] is None
    assert client.get("/_hub/me/apps").status_code == 401


def test_suspended_user_loses_session(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    conn = connect(settings.database_path)
    conn.execute("UPDATE users SET status = 'suspended'")
    conn.close()
    assert client.get("/_hub/me/apps").status_code == 401
    client.cookies.clear()
    response = client.post("/_hub/login", json={"email": "ada@example.com", "password": OWNER["password"]})
    assert response.status_code == 401


def test_login_before_setup(client: TestClient) -> None:
    response = client.post("/_hub/login", json={"email": "a@example.com", "password": "x" * 12})
    assert response.status_code == 409
