"""Iteration 5: changes in the hub reach apps, and drift corrects itself."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi.testclient import TestClient

from studiohub import apps, jobs, jws
from studiohub.config import Settings
from studiohub.db import connect, transaction
from studiohub.keys import ensure_signing_key
from tests.conftest import CaptureMailer, accept_invite


class FakeApp:
    """Stands in for an app's /_studio/ endpoints, checking every token like a real app would."""

    def __init__(self, client: TestClient, audience: str = "mail") -> None:
        keys = client.get("/.well-known/jwks.json").json()["keys"]
        self.keys = {
            k["kid"]: Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(k["x"] + "=="))
            for k in keys
        }
        self.audience = audience
        self.calls: list[tuple[str, str, Any]] = []
        self.down = False
        self.local_users: list[dict[str, Any]] = []

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        claims = jws.verify(
            headers["Authorization"].removeprefix("Bearer "), self.keys, audience=self.audience
        )
        assert claims["sub"] == "studiohub" and claims["iss"].startswith("hub_")
        if self.down:
            return 503, b"down for maintenance"
        path = "/" + url.split("://", 1)[1].split("/", 1)[1]
        self.calls.append((method, path, json.loads(body) if body else None))
        if method == "GET" and path.endswith("/local-users"):
            return 200, json.dumps({"data": self.local_users}).encode()
        return 200, b"{}"

    def take(self) -> list[tuple[str, str, Any]]:
        calls, self.calls = self.calls, []
        return calls


@pytest.fixture
def fake(client: TestClient, with_apps: dict[str, str]) -> FakeApp:
    return FakeApp(client)


def run(settings: Settings, fake: FakeApp, moment: datetime | None = None) -> None:
    jobs.JobRunner(settings, fake).tick(moment)


def test_provisioning_and_user_changes_reach_the_app(
    client: TestClient, with_apps: dict[str, str], settings: Settings, fake: FakeApp, mailer: CaptureMailer
) -> None:
    ledger = FakeApp(client, "ledger")
    both = lambda m, u, h, b: (fake if "9001" in u else ledger)(m, u, h, b)  # noqa: E731
    jobs.JobRunner(settings, both).tick()
    first = [
        ("POST", "/_studio/accounts/acme-bakery/provision"),
        ("GET", "/_studio/accounts/acme-bakery/local-users"),
    ]
    assert [c[:2] for c in fake.take()] == first
    assert [c[:2] for c in ledger.take()] == first

    bo = client.post(
        "/_hub/users",
        json={"email": "bo@example.com", "name": "Bo", "grants": [{"app": "mail", "role": "editor"}]},
        headers=with_apps,
    ).json()
    jobs.JobRunner(settings, both).tick()
    assert fake.take() == []  # invited people can't open anything yet

    accept_invite(client, mailer, "bo@example.com", "bo's good password")
    jobs.JobRunner(settings, both).tick()
    [(method, path, doc)] = fake.take()
    assert (method, path) == ("PUT", f"/_studio/accounts/acme-bakery/users/{bo['id']}")
    assert doc == {
        "id": bo["id"],
        "userName": "bo@example.com",
        "name": {"formatted": "Bo"},
        "emails": [{"value": "bo@example.com", "primary": True}],
        "active": True,
        "role": "editor",
    }
    assert ledger.take() == []  # Bo has no LedgerStudio


def test_quick_changes_become_one_call_with_the_latest_state(
    client: TestClient, with_apps: dict[str, str], settings: Settings, fake: FakeApp, mailer: CaptureMailer
) -> None:
    bo = client.post("/_hub/users", json={"email": "bo@example.com"}, headers=with_apps).json()
    accept_invite(client, mailer, "bo@example.com", "bo's good password")
    from tests.conftest import OWNER, sign_in

    owner = sign_in(client, OWNER["email"], OWNER["password"])
    run(settings, fake)
    fake.take()
    for role in ("viewer", "editor", "owner"):
        client.put(f"/_hub/users/{bo['id']}/apps/mail", json={"role": role}, headers=owner)
    run(settings, fake)
    calls = [c for c in fake.take() if "/users/" in c[1]]
    assert len(calls) == 1 and calls[0][2]["role"] == "owner"

    client.delete(f"/_hub/users/{bo['id']}/apps/mail", headers=owner)
    run(settings, fake)
    assert fake.take() == [("DELETE", f"/_studio/accounts/acme-bakery/users/{bo['id']}", None)]

    client.put(f"/_hub/users/{bo['id']}/apps/mail", json={"role": "viewer"}, headers=owner)
    client.patch(f"/_hub/users/{bo['id']}", json={"status": "suspended"}, headers=owner)
    run(settings, fake)
    assert [c[0] for c in fake.take()] == ["DELETE"]  # suspended people are removed from apps

    client.patch(f"/_hub/users/{bo['id']}", json={"status": "active"}, headers=owner)
    run(settings, fake)
    assert [c[0] for c in fake.take()] == ["PUT"]
    client.delete(f"/_hub/users/{bo['id']}", headers=owner)
    run(settings, fake)
    assert [c[0] for c in fake.take()] == ["DELETE"]


def test_sign_out_everywhere_reaches_apps(
    client: TestClient, with_apps: dict[str, str], settings: Settings, fake: FakeApp
) -> None:
    me = client.get("/_hub/session").json()["user"]
    client.put(f"/_hub/users/{me['id']}/apps/mail", json={"role": "owner"}, headers=with_apps)
    run(settings, fake)
    fake.take()
    client.post("/_hub/me/sign-out-everywhere", headers=with_apps)
    run(settings, fake)
    assert fake.take() == [("POST", "/_studio/accounts/acme-bakery/sessions/revoke", {"user_id": me["id"]})]


def test_retries_then_gives_up_then_resyncs(
    client: TestClient, with_apps: dict[str, str], settings: Settings, fake: FakeApp
) -> None:
    run(settings, fake)  # provisioning
    fake.take()
    me = client.get("/_hub/session").json()["user"]
    client.put(f"/_hub/users/{me['id']}/apps/mail", json={"role": "owner"}, headers=with_apps)
    fake.down = True
    moment = datetime.now(UTC)
    for wait in (0, *jobs.BACKOFF):
        moment += timedelta(seconds=wait + 1)
        run(settings, fake, moment)
    conn = connect(settings.database_path)
    job = conn.execute("SELECT * FROM jobs WHERE type = 'user'").fetchone()
    assert job["status"] == "failed" and job["attempts"] == len(jobs.BACKOFF) + 1
    assert "503" in job["last_error"]
    listed = client.get("/_hub/apps").json()["data"]
    assert next(a for a in listed if a["slug"] == "mail")["sync"]["failed"] == 1

    # The app is back: the next successful call turns the failure into a full resync.
    fake.down = False
    with transaction(conn):
        jobs.enqueue(conn, "revoke_sessions", job["app_id"], job["account_id"], me["id"])
    run(settings, fake, moment)
    run(settings, fake, moment)
    paths = [c[1] for c in fake.take()]
    assert "/_studio/accounts/acme-bakery/sync" in paths
    failed = conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE status = 'failed' AND app_id = ?", (job["app_id"],)
    )
    assert failed.fetchone()[0] == 0
    conn.close()


def test_admin_can_ask_for_a_resync(client: TestClient, with_apps: dict[str, str], settings: Settings,
                                    fake: FakeApp) -> None:  # fmt: skip
    assert client.post("/_hub/apps/mail/resync", headers=with_apps).status_code == 202
    assert client.post("/_hub/apps/nope/resync", headers=with_apps).status_code == 404
    run(settings, fake)
    assert ("POST", "/_studio/accounts/acme-bakery/sync", {}) in fake.take()


# ---------------------------------------------------------------------------
# The API apps call


@pytest.fixture
def credential(with_apps: dict[str, str], settings: Settings) -> dict[str, str]:
    conn = connect(settings.database_path)
    with transaction(conn):
        app_id = conn.execute("SELECT id FROM apps WHERE slug = 'mail'").fetchone()["id"]
        token = apps.new_credential(conn, app_id)
    conn.close()
    return {"Authorization": f"Bearer {token}"}


def test_app_api_needs_its_credential(client: TestClient, credential: dict[str, str]) -> None:
    client.cookies.clear()
    assert client.get("/_hub/api/apps/mail/accounts").status_code == 401
    assert (
        client.get("/_hub/api/apps/mail/accounts", headers={"Authorization": "Bearer nope"}).status_code
        == 401
    )
    # One app's credential doesn't open another's API.
    assert client.get("/_hub/api/apps/ledger/accounts", headers=credential).status_code == 401
    assert (
        client.get("/_hub/api/apps/mail/accounts", headers=credential).json()["data"][0]["account"]
        == "acme-bakery"
    )


def test_pull_with_version(client: TestClient, with_apps: dict[str, str], credential: dict[str, str]) -> None:
    me = client.get("/_hub/session").json()["user"]
    url = "/_hub/api/apps/mail/accounts/acme-bakery/users"
    first = client.get(url, headers=credential).json()
    assert first["changed"] is True and first["users"] == []
    again = client.get(url, params={"version": first["version"]}, headers=credential).json()
    assert again == {"version": first["version"], "changed": False}

    client.put(f"/_hub/users/{me['id']}/apps/mail", json={"role": "owner"}, headers=with_apps)
    after = client.get(url, params={"version": first["version"]}, headers=credential).json()
    assert after["changed"] is True and after["version"] > first["version"]
    assert [u["userName"] for u in after["users"]] == ["ada@example.com"]
    assert client.get("/_hub/api/apps/mail/accounts/nobody/users", headers=credential).status_code == 404


def test_events(client: TestClient, credential: dict[str, str]) -> None:
    sent = {"type": "started", "payload": {"version": "0.9.1"}}
    assert client.post("/_hub/api/apps/mail/events", json=sent, headers=credential).status_code == 204
    failure = {"type": "migration_failed", "account": "acme-bakery", "payload": {"error": "disk full"}}
    assert client.post("/_hub/api/apps/mail/events", json=failure, headers=credential).status_code == 204
    mail = next(a for a in client.get("/_hub/apps").json()["data"] if a["slug"] == "mail")
    assert mail["version"] == "0.9.1" and mail["sync"]["last_heard_at"]


# ---------------------------------------------------------------------------
# Tokens


def test_tokens_are_strict(settings: Settings) -> None:
    settings.keys_dir.mkdir(parents=True, exist_ok=True)
    key = ensure_signing_key(settings)
    keys = {key.kid: key.public}
    token = jws.sign(key, {"aud": "mail", "sub": "studiohub"})
    assert jws.verify(token, keys, audience="mail")["sub"] == "studiohub"
    for bad, audience, at in (
        (token, "ledger", None),
        (token, "mail", 10**10),
        (token[:-4] + "AAAA", "mail", None),
        ("a.b", "mail", None),
    ):
        with pytest.raises(jws.InvalidToken):
            jws.verify(bad, keys, audience=audience, now=at)
