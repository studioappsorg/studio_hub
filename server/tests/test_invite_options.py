"""An app that asks for more when someone's invited (Inbox: the mailbox address)."""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient

from studiohub import apps, jobs
from studiohub.config import Settings
from studiohub.db import connect, transaction
from tests.conftest import CaptureMailer, accept_invite

INBOX = {
    "slug": "inbox",
    "name": "Inbox",
    "version": "0.27.0",
    "contract": 1,
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "member", "name": "Member"}],
    "default_role": "member",
    "port": 8080,
    "invite_options": True,
}


class FakeInbox:
    def __init__(self) -> None:
        self.held: dict[str, str] = {}
        self.calls: list[tuple[str, str, Any]] = []
        self.down = False

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        assert headers["Authorization"].startswith("Bearer ")
        self.calls.append((method, url, json.loads(body) if body else None))
        if self.down:
            return 0, b"refused"
        if method == "GET" and "/invite-options?" in url:
            fields = [
                {"key": "address", "label": "Mailbox address", "type": "address", "value": "bo",
                 "domain": "acme.test", "domains": ["acme.test"]},
                {"key": "own_domains", "label": "Domains they can add", "type": "number", "value": 0},
            ]  # fmt: skip
            return 200, json.dumps({"fields": fields}).encode()
        if method == "POST" and url.endswith("/invite-options/check"):
            sent = json.loads(body or b"{}")
            address = sent["values"].get("address", "")
            if address in self.held.values():
                return 200, json.dumps({"problems": {"address": f"{address} is taken."}}).encode()
            self.held[sent["user_id"]] = address
            return 200, json.dumps({"problems": {}, "address": address}).encode()
        return 404, b"{}"


def _setup(settings: Settings, client: TestClient) -> FakeInbox:
    conn = connect(settings.database_path)
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        app_id = apps.register(conn, apps.Manifest.model_validate(INBOX), "http://127.0.0.1:9010")
        apps.enable(conn, account, app_id)
    conn.close()
    fake = FakeInbox()
    client.app.state.app_transport = fake  # type: ignore[attr-defined]
    return fake


def test_the_inbox_address_is_chosen_and_checked_when_inviting(
    client: TestClient, owner: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    fake = _setup(settings, client)
    listed = {a["slug"]: a for a in client.get("/_hub/apps", headers=owner).json()["data"]}
    assert listed["inbox"]["invite_options"] is True

    fields = client.get("/_hub/users/invite-options/inbox?name=Bo&email=bo@example.com", headers=owner).json()
    assert [f["key"] for f in fields["fields"]] == ["address", "own_domains"]
    assert "person=Bo" in fake.calls[-1][1] and "email=bo%40example.com" in fake.calls[-1][1]

    invite = {
        "email": "bo@example.com",  # an address outside this business
        "name": "Bo",
        "grants": [{"app": "inbox", "role": "member"}],
        "app_options": {"inbox": {"address": "bo@acme.test", "own_domains": 1, "own_addresses": 2}},
    }
    response = client.post("/_hub/users", json=invite, headers=owner)
    assert response.status_code == 201, response.text
    user_id = response.json()["id"]
    assert fake.held == {user_id: "bo@acme.test"}  # checked with the id the person ends up with

    # The same address for someone else: stopped, and nobody's invited.
    again = {**invite, "email": "cy@example.com", "name": "Cy"}
    refused = client.post("/_hub/users", json=again, headers=owner)
    assert refused.status_code == 422
    assert refused.json()["problems"] == {"inbox": {"address": "bo@acme.test is taken."}}
    users = [u["email"] for u in client.get("/_hub/users", headers=owner).json()["data"]]
    assert "cy@example.com" not in users

    # Inbox hears the choices with the person once they've accepted.
    accept_invite(client, mailer, "bo@example.com", "bo's long password")
    conn = connect(settings.database_path)
    app_id = conn.execute("SELECT id FROM apps WHERE slug = 'inbox'").fetchone()["id"]
    doc = jobs.user_document(conn, user_id, app_id)
    conn.close()
    assert doc is not None
    assert doc["urn:studioapps:options"] == {"address": "bo@acme.test", "own_domains": 1, "own_addresses": 2}


def test_an_app_that_doesnt_answer_stops_the_invite(
    client: TestClient, owner: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    fake = _setup(settings, client)
    fake.down = True
    fields = client.get("/_hub/users/invite-options/inbox", headers=owner).json()
    assert fields["fields"] == [] and "isn't answering" in fields["problem"]
    response = client.post(
        "/_hub/users",
        json={"email": "bo@example.com", "name": "Bo", "grants": [{"app": "inbox", "role": "member"}],
              "app_options": {"inbox": {"address": "bo@acme.test"}}},
        headers=owner,
    )  # fmt: skip
    assert response.status_code == 503
    assert not [e for e in mailer.sent if e.to == "bo@example.com"]

    # Not given the app: its options are ignored and nothing is asked.
    fake.calls.clear()
    plain = {"email": "cy@example.com", "name": "Cy", "app_options": {"inbox": {"address": "cy@acme.test"}}}
    assert client.post("/_hub/users", json=plain, headers=owner).status_code == 201
    assert fake.calls == []
