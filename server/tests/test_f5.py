"""Iteration F5: search everywhere (design §7.4). One search over the hub and every app the person
can open, filtered by their role in each, never held up by a slow app."""

from __future__ import annotations

import json
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studiohub import accounts, apps
from studiohub.config import Settings
from studiohub.db import connect, transaction
from tests.conftest import sign_in
from tests.test_f4 import CAMPAIGN, LEDGER, claims

FORMS = {
    "slug": "forms",
    "name": "Forms",
    "version": "0.13.0",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "member", "name": "Member"}],
    "default_role": "member",
    "search": True,
}


class Apps:
    """Answers search the way contract 2 apps do: by the person's role in the app."""

    def __init__(self) -> None:
        self.slow: dict[str, float] = {}
        self.asked: list[tuple[str, dict[str, Any]]] = []

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        port = url.split(":", 2)[2][:4]
        slug = {"9001": "mail", "9002": "ledger", "9003": "forms"}[port]
        who = claims(headers)
        self.asked.append((slug, who))
        time.sleep(self.slow.get(slug, 0))
        q = url.split("q=", 1)[1].split("&", 1)[0]
        if "sam" not in q.lower():
            return 200, b'{"results": []}'
        results = {
            "ledger": [
                {
                    "type": "invoice",
                    "title": "INV-0042",
                    "subtitle": "Sam Lee · $1,250.00 · overdue",
                    "link": "/ledger/invoices/inv_42?books=ent_1",
                },
                {"type": "contact", "title": "Sam Lee", "subtitle": "Customer", "link": "contacts/con_1"},
            ],
            "mail": [
                {
                    "type": "subscriber",
                    "title": "sam@example.com",
                    "subtitle": "Sam Lee · News",
                    "link": "/mail/contacts/con_9",
                }
            ],
            "forms": [
                {
                    "type": "answer",
                    "title": "Sam Lee",
                    "subtitle": "Booking enquiry · 2 Dec",
                    "link": "/forms/forms/frm_1/submissions?open=sub_1",
                },
                {"type": "answer", "title": "", "link": "/x"},
                {"type": "answer", "title": "Escape", "link": "https://evil.example/"},
            ],
        }[slug]
        if slug == "ledger" and who["role"] == "accountant":
            results = results[:1]
        return 200, json.dumps({"results": results}).encode()


@pytest.fixture
def searching(client: TestClient, owner: dict[str, str], settings: Settings) -> Apps:
    fake = Apps()
    client.app.state.app_transport = fake  # type: ignore[attr-defined]
    conn = connect(settings.database_path)
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        owner_id = conn.execute("SELECT id FROM users").fetchone()["id"]
        for manifest, port in ((CAMPAIGN, 9001), (LEDGER, 9002), (FORMS, 9003)):
            app_id = apps.register(
                conn, apps.Manifest.model_validate({**manifest, "search": True}), f"http://127.0.0.1:{port}"
            )
            apps.enable(conn, account, app_id)
            row = conn.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
            apps.set_grant(conn, owner_id, row, "owner")
        member = accounts.create_user(
            conn,
            account_id=account,
            email="mo@example.com",
            name="Mo Member",
            role="user",
            password="answers answers answers",
        )
        forms = conn.execute("SELECT * FROM apps WHERE slug = 'forms'").fetchone()
        apps.set_grant(conn, member, forms, "member")
        accounts.create_user(
            conn,
            account_id=account,
            email="sam.helper@example.com",
            name="Sam Helper",
            role="admin",
            password="helping helping helping",
        )
    conn.close()
    return fake


def test_one_search_finds_the_customer_everywhere(client: TestClient, searching: Apps) -> None:
    found = client.get("/_hub/me/search", params={"q": "Sam"})
    assert found.status_code == 200, found.text
    body = found.json()
    groups = {g["app"]: g for g in body["groups"]}
    assert set(groups) == {"ledger", "mail", "forms"} and body["slow"] == []
    assert groups["ledger"]["results"][0] == {
        "type": "invoice",
        "title": "INV-0042",
        "subtitle": "Sam Lee · $1,250.00 · overdue",
        "link": "/ledger/invoices/inv_42?books=ent_1",
    }
    assert groups["ledger"]["results"][1]["link"] == "/ledger/contacts/con_1"  # made inside the app
    assert [r["title"] for r in groups["forms"]["results"]] == [
        "Sam Lee",
        "Escape",
    ]  # an empty title is dropped
    assert groups["forms"]["results"][1]["link"] == "/forms/"  # never off the app
    # The owner finds the hub's own too: a person by name.
    assert any(r["type"] == "person" and r["title"] == "Sam Helper" for r in body["hub"])
    # Each app was told who's asking and their role there.
    asked = {slug: who for slug, who in searching.asked}
    assert (
        asked["ledger"]["role"] == "owner"
        and asked["ledger"]["sub"] == "studiohub"
        and asked["ledger"]["user"]
    )

    screens = client.get("/_hub/me/search", params={"q": "ledger"}).json()["hub"]
    assert {
        "type": "app",
        "title": "Open Ledger",
        "subtitle": "App",
        "link": "/ledger/",
        "app": "ledger",
    } in screens
    assert (
        client.get("/_hub/me/search", params={"q": "backups"}).json()["hub"][0]["link"] == "/settings/backups"
    )
    assert client.get("/_hub/me/search", params={"q": ""}).status_code == 422


def test_no_access_means_no_results(client: TestClient, searching: Apps) -> None:
    sign_in(client, "mo@example.com", "answers answers answers")
    body = client.get("/_hub/me/search", params={"q": "Sam"}).json()
    assert [g["app"] for g in body["groups"]] == ["forms"]  # never Ledger or Campaign
    assert {slug for slug, _ in searching.asked} == {"forms"}  # they weren't even asked
    assert not any(r["type"] == "person" for r in body["hub"])  # people are for admins
    assert not any(
        r["link"] in ("/settings/backups", "/people")
        for r in client.get("/_hub/me/search", params={"q": "people backups"}).json()["hub"]
    )
    assert client.get("/_hub/me/search", params={"q": "open forms"}).json()["hub"][0]["link"] == "/forms/"


def test_a_slow_app_doesnt_hold_up_the_others(client: TestClient, searching: Apps) -> None:
    searching.slow["ledger"] = 2.0
    started = time.monotonic()
    body = client.get("/_hub/me/search", params={"q": "Sam"}).json()
    took = time.monotonic() - started
    assert took < 1.5, took
    assert {g["app"] for g in body["groups"]} == {"mail", "forms"} and body["slow"] == ["Ledger"]


def test_the_box_is_served_for_the_bar(client: TestClient) -> None:
    script = client.get("/_hub/search.js")
    assert script.status_code == 200 and "StudioHubSearch" in script.text and "/_hub/me/search" in script.text
    assert client.get("/_hub/search.css").status_code == 200
    assert "/_hub/search.js" in client.get("/_hub/bar.js").text
