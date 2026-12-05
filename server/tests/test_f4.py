"""Iteration F4: the live Home screen. App figures, needs attention from apps, recent activity,
each filtered to what the person may see (design §7)."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studiohub import accounts, apps, dashboard, jobs
from studiohub.config import Settings
from studiohub.db import connect, transaction
from tests.conftest import OWNER, sign_in

LEDGER = {
    "slug": "ledger",
    "name": "Ledger",
    "version": "0.13.0",
    "contract": 2,
    "roles": [
        {"id": "owner", "name": "Owner"},
        {"id": "bookkeeper", "name": "Bookkeeper"},
        {"id": "accountant", "name": "Accountant"},
    ],
    "default_role": "bookkeeper",
    "events": [
        {"type": "invoice.paid", "summary": "Invoice {number} paid by {customer.name}", "feed": True},
        {"type": "invoice.sent", "summary": "Invoice {number} sent", "feed": False},
    ],
    "stats": [
        {
            "id": "owed_to_you",
            "label": "Owed to you",
            "format": "money",
            "link": "/ledger/invoices?status=unpaid",
            "roles": ["owner", "bookkeeper"],
        },
        {"id": "cash_month", "label": "Cash this month", "format": "money"},
        {"id": "overdue", "label": "Overdue", "format": "number"},
    ],
    "attention": True,
}
CAMPAIGN = {
    "slug": "mail",
    "name": "Campaign",
    "version": "0.12.0",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "editor", "name": "Editor"}],
    "default_role": "editor",
    "events": [
        {
            "type": "campaign.sent",
            "summary": "{name} sent to {count} people",
            "feed": True,
            "roles": ["owner"],
        }
    ],
    "stats": [
        {"id": "sent_month", "label": "Sent this month"},
        {"id": "subscribers", "label": "Subscribers"},
    ],
    "attention": True,
}


def claims(headers: dict[str, str]) -> dict[str, Any]:
    body = headers["Authorization"].split(" ", 1)[1].split(".")[1]
    return dict(json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))))


class Apps:
    """Answers the hub's signed calls the way contract 2 apps do."""

    def __init__(self) -> None:
        self.down: set[str] = set()
        self.overdue = 3
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        slug = "mail" if ":9001" in url else "ledger"
        path = url.split(":900", 1)[1][1:]
        self.calls.append((path, claims(headers) if "Authorization" in headers else {}))
        if slug in self.down:
            return 0, b"Connection refused"
        if path.endswith("/stats"):
            figures = (
                {
                    "owed_to_you": {"value": 1250.5, "text": "$1,250.50"},
                    "cash_month": {"value": 300, "text": "$300.00"},
                    "overdue": self.overdue,
                }
                if slug == "ledger"
                else {"sent_month": 1200, "subscribers": {"value": 340, "text": "340"}}
            )
            return 200, json.dumps({"stats": figures}).encode()
        if "/attention" in path:
            role = claims(headers)["role"]
            if slug == "mail":
                return (
                    200,
                    b'{"items": [{"key": "bounces", "text": "2 bounces", "count": 2, "level": "normal"}]}',
                )
            items = [{"key": "inbox", "text": "Nothing in Inbox", "count": 0, "link": "/ledger/inbox"}]
            if role in ("owner", "bookkeeper"):
                items.append(
                    {
                        "key": "overdue",
                        "text": f"{self.overdue} overdue invoices",
                        "count": self.overdue,
                        "link": "/ledger/invoices?status=overdue",
                        "level": "urgent",
                    }
                )
            items.append({"key": "evil", "text": "Escape", "link": "https://evil.example/x"})
            return 200, json.dumps({"items": items}).encode()
        return 200, b"{}"


@pytest.fixture
def home(client: TestClient, owner: dict[str, str], settings: Settings) -> dict[str, Any]:
    fake = Apps()
    client.app.state.app_transport = fake  # type: ignore[attr-defined]
    conn = connect(settings.database_path)
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        owner_id = conn.execute("SELECT id FROM users").fetchone()["id"]
        creds = {}
        for manifest, upstream in ((CAMPAIGN, "http://127.0.0.1:9001"), (LEDGER, "http://127.0.0.1:9002")):
            app_id = apps.register(conn, apps.Manifest.model_validate(manifest), upstream)
            apps.enable(conn, account, app_id)
            creds[manifest["slug"]] = apps.new_credential(conn, app_id)
            row = conn.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
            apps.set_grant(conn, owner_id, row, "owner")
        accountant = accounts.create_user(
            conn,
            account_id=account,
            email="acc@example.com",
            name="Al Accountant",
            role="user",
            password="numbers numbers numbers",
        )
        ledger = conn.execute("SELECT * FROM apps WHERE slug = 'ledger'").fetchone()
        apps.set_grant(conn, accountant, ledger, "accountant")
    conn.close()
    return {"fake": fake, "owner": owner, "owner_id": owner_id, "accountant": accountant, "creds": creds}


def _paid(client: TestClient, credential: str, number: str, event_id: str) -> None:
    sent = client.post(
        "/_hub/api/apps/ledger/events",
        json={
            "id": event_id,
            "type": "invoice.paid",
            "account": OWNER["username"],
            "occurred_at": "2026-12-06T01:00:00Z",
            "link": f"/ledger/invoices/{number}",
            "data": {"number": number, "customer": {"name": "Sam Lee"}},
        },
        headers={"Authorization": f"Bearer {credential}"},
    )
    assert sent.status_code == 204, sent.text


def test_owner_sees_figures_attention_and_activity(client: TestClient, home: dict[str, Any]) -> None:
    fake: Apps = home["fake"]
    _paid(client, home["creds"]["ledger"], "INV-0042", "evt_1")
    _paid(client, home["creds"]["ledger"], "INV-0042", "evt_1")  # sent twice: kept once

    view = client.get("/_hub/me/home").json()
    tiles = {t["slug"]: t for t in view["tiles"]}
    assert [f["id"] for f in tiles["ledger"]["figures"]] == ["owed_to_you", "cash_month"]
    assert tiles["ledger"]["figures"][0] == {
        "id": "owed_to_you",
        "label": "Owed to you",
        "format": "money",
        "value": 1250.5,
        "text": "$1,250.50",
        "link": "/ledger/invoices?status=unpaid",
    }
    assert [f["text"] for f in tiles["mail"]["figures"]] == [None, "340"] and tiles["mail"]["figures"][0][
        "value"
    ] == 1200
    assert tiles["ledger"]["role"] == "Owner" and len(tiles["ledger"]["available"]) == 3

    items = view["attention"]["items"]
    overdue = next(i for i in items if i["key"] == "ledger:overdue")
    assert overdue == {
        "key": "ledger:overdue",
        "tone": "danger",
        "title": "3 overdue invoices",
        "detail": "",
        "href": "/ledger/invoices?status=overdue",
        "app": "ledger",
        "count": 3,
    }
    assert items[0]["key"] == "ledger:overdue"  # urgent first
    assert not any(i["key"] == "ledger:inbox" for i in items)  # a count of 0 needs nothing
    assert next(i for i in items if i["key"] == "ledger:evil")["href"] == "/ledger/"  # never off the app
    assert all(i["href"].startswith(f"/{i['app']}/") for i in items if "app" in i)
    asked = [c for p, c in fake.calls if "/attention" in p and c.get("aud") == "ledger"]
    assert (
        asked[0]["user"] == home["owner_id"]
        and asked[0]["role"] == "owner"
        and asked[0]["sub"] == "studiohub"
    )

    assert view["activity"] == [
        {
            "at": "2026-12-06T01:00:00Z",
            "app": "ledger",
            "app_name": "Ledger",
            "text": "Invoice INV-0042 paid by Sam Lee",
            "link": "/ledger/invoices/INV-0042",
        }
    ]

    # Cached: asking again within 2 minutes doesn't call the apps.
    before = len(fake.calls)
    client.get("/_hub/me/attention")
    assert len(fake.calls) == before

    # Choosing figures, and only ones the role allows.
    chosen = client.put(
        "/_hub/me/home/tiles/ledger", json={"stats": ["overdue", "nope"]}, headers=home["owner"]
    )
    assert chosen.json()["chosen"] == ["overdue"]
    view = client.get("/_hub/me/home").json()
    assert [f["id"] for f in {t["slug"]: t for t in view["tiles"]}["ledger"]["figures"]] == ["overdue"]
    assert (
        client.put("/_hub/me/home/tiles/nope", json={"stats": []}, headers=home["owner"]).status_code == 404
    )


def test_accountant_sees_only_what_their_role_allows(
    client: TestClient, home: dict[str, Any], settings: Settings
) -> None:
    _paid(client, home["creds"]["ledger"], "INV-7", "evt_7")
    sent = client.post(
        "/_hub/api/apps/mail/events",
        headers={"Authorization": f"Bearer {home['creds']['mail']}"},
        json={
            "id": "c1",
            "occurred_at": "2026-12-06T02:00:00Z",
            "type": "campaign.sent",
            "account": OWNER["username"],
            "data": {"name": "December news", "count": 340},
        },
    )
    assert sent.status_code == 204
    sign_in(client, "acc@example.com", "numbers numbers numbers")
    view = client.get("/_hub/me/home").json()
    assert [t["slug"] for t in view["tiles"]] == ["ledger"]  # no Campaign tile without Campaign access
    ledger = view["tiles"][0]
    assert [f["id"] for f in ledger["figures"]] == ["cash_month", "overdue"]  # not "Owed to you"
    assert [a["id"] for a in ledger["available"]] == ["cash_month", "overdue"]
    assert not any(i.get("app") == "mail" for i in view["attention"]["items"])
    assert not any(
        i["key"] == "ledger:overdue" for i in view["attention"]["items"]
    )  # the app filtered by role
    assert [a["text"] for a in view["activity"]] == ["Invoice INV-7 paid by Sam Lee"]

    sign_in(client, OWNER["email"], OWNER["password"])
    texts = [a["text"] for a in client.get("/_hub/me/home").json()["activity"]]
    assert texts == ["December news sent to 340 people", "Invoice INV-7 paid by Sam Lee"]


def test_put_aside_for_a_day_unless_it_grows(
    client: TestClient, home: dict[str, Any], settings: Settings
) -> None:
    fake: Apps = home["fake"]
    assert any(i["key"] == "ledger:overdue" for i in client.get("/_hub/me/attention").json()["items"])
    put = client.post("/_hub/me/attention/ledger:overdue/dismiss", json={"count": 3}, headers=home["owner"])
    assert put.status_code == 200
    assert not any(i["key"] == "ledger:overdue" for i in client.get("/_hub/me/attention").json()["items"])

    fake.overdue = 4
    conn = connect(settings.database_path)
    with transaction(conn):
        conn.execute("UPDATE app_attention SET fetched_at = '2000-01-01T00:00:00.000Z'")
    conn.close()
    items = client.get("/_hub/me/attention").json()["items"]
    assert next(i for i in items if i["key"] == "ledger:overdue")["title"] == "4 overdue invoices"


def test_a_stopped_app_leaves_home_working(
    client: TestClient, home: dict[str, Any], settings: Settings
) -> None:
    fake: Apps = home["fake"]
    client.get("/_hub/me/home")
    fake.down.add("ledger")
    conn = connect(settings.database_path)
    with transaction(conn):
        conn.execute("UPDATE app_stats SET fetched_at = '2000-01-01T00:00:00.000Z'")
        conn.execute("UPDATE app_attention SET fetched_at = '2000-01-01T00:00:00.000Z'")
    conn.close()
    response = client.get("/_hub/me/home")
    assert response.status_code == 200
    tiles = {t["slug"]: t for t in response.json()["tiles"]}
    assert tiles["ledger"]["figures"] == [] and tiles["ledger"]["unavailable"] is True
    assert len(tiles["mail"]["figures"]) == 2
    assert not any(i.get("app") == "ledger" for i in response.json()["attention"]["items"])


def test_figures_are_fetched_every_ten_minutes_and_activity_kept_90_days(
    client: TestClient, home: dict[str, Any], settings: Settings
) -> None:
    fake: Apps = home["fake"]
    start = datetime.now(UTC)
    jobs.JobRunner(settings, fake, health=True).tick(start)
    conn = connect(settings.database_path)
    assert conn.execute("SELECT COUNT(*) FROM app_stats WHERE error = ''").fetchone()[0] == 2
    stats_calls = len([p for p, _ in fake.calls if p.endswith("/stats")])
    assert dashboard.refresh_due(settings, conn, fake) == 0  # fresh: nothing asked
    assert len([p for p, _ in fake.calls if p.endswith("/stats")]) == stats_calls

    _paid(client, home["creds"]["ledger"], "INV-1", "evt_old")
    with transaction(conn):
        old = (start - timedelta(days=91)).isoformat().replace("+00:00", "Z")
        conn.execute("UPDATE events SET received_at = ? WHERE app_event_id = 'evt_old'", (old,))
        assert dashboard.trim(conn) == 1
    conn.close()
