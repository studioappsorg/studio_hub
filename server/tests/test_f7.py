"""Iteration F7: recipes (design §6.5) and apps' own links (§6.8).

Fake contract 2 apps declare the real apps' events and actions as far as the recipes use them.
Forms also has its own Campaign link per form, which the hub can be told about and switch off.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studiohub import apps, jobs, recipes
from studiohub.config import Settings
from studiohub.db import connect, transaction
from tests.conftest import OWNER, CaptureMailer

_TEXT = {"type": "string"}
_SOURCE = {"app": "", "id": "", "name": ""}

LEDGER = {
    "slug": "ledger",
    "name": "Ledger",
    "version": "0.21.0",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "bookkeeper", "name": "Bookkeeper"}],
    "default_role": "bookkeeper",
    "events": [
        {
            "type": "invoice.paid",
            "example": {
                "invoice_id": "doc_1",
                "number": "INV-0042",
                "email": "sam@example.com",
                "total": "120.00",
                "currency": "AUD",
                "customer": {"name": "Sam Lee", "email": "sam@example.com"},
                "source": {"app": "pages", "id": "ord_1", "name": "Order 1001"},
            },
        }
    ],
    "actions": [
        {
            "id": "invoice.send",
            "name": "Send an invoice",
            "input": {"type": "object", "required": ["invoice_id"], "properties": {"invoice_id": _TEXT}},
            "returns": ["invoice_id", "sent_at"],
        }
    ],
}
CAMPAIGN = {
    "slug": "mail",
    "name": "Campaign",
    "version": "0.18.0",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}],
    "default_role": "owner",
    "actions": [
        {
            "id": "notification.send",
            "name": "Send an email in your brand",
            "input": {
                "type": "object",
                "required": ["to", "subject", "text"],
                "additionalProperties": False,
                "properties": {"to": _TEXT, "subject": _TEXT, "text": _TEXT, "reply_to": _TEXT},
            },
            "returns": ["id", "status"],
        },
        {
            "id": "list.subscribe",
            "name": "Add to a list",
            "input": {
                "type": "object",
                "required": ["list_id", "email"],
                "additionalProperties": False,
                "properties": {"list_id": _TEXT, "email": _TEXT, "name": _TEXT, "consent_source": _TEXT},
            },
            "returns": ["subscriber_id", "created"],
        },
        {
            "id": "contact.suppress",
            "name": "Stop all email to someone",
            "input": {
                "type": "object",
                "required": ["email"],
                "properties": {"email": _TEXT, "reason": _TEXT},
            },
            "returns": ["email", "suppressed"],
        },
    ],
}
FORMS = {
    "slug": "forms",
    "name": "Forms",
    "version": "0.18.0",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}],
    "default_role": "owner",
    "links": True,
    "events": [
        {
            "type": "response.received",
            "example": {
                "response_id": "sub_1",
                "form_id": "frm_1",
                "form_name": "Newsletter signup",
                "name": "Sam Lee",
                "email": "sam@example.com",
                "consent": True,
            },
        }
    ],
    "actions": [
        {
            "id": "response.get",
            "name": "Get an answer",
            "input": {"type": "object", "properties": {"response_id": _TEXT}},
            "returns": ["email"],
        }
    ],
}
BOOKINGS = {
    "slug": "bookings",
    "name": "Bookings",
    "version": "0.29.0",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}],
    "default_role": "owner",
    "events": [{"type": "booking.created", "example": {"id": "bkg_1", "title": "Massage"}}],
}
PORTS = {"ledger": 9201, "mail": 9202, "forms": 9203, "bookings": 9204}


class FakeApps:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.done: dict[str, dict[str, Any]] = {}
        self.links: dict[str, dict[str, Any]] = {
            "campaign:frm_1": {
                "id": "campaign:frm_1",
                "name": "Newsletter signup → Campaign list “News”",
                "recipe": "form_answer_to_contact",
                "on": True,
                "match": {"form_id": "frm_1"},
                "covered_by": None,
            },
            "campaign:frm_2": {
                "id": "campaign:frm_2",
                "name": "Workshop enquiry → Campaign list “Workshops”",
                "recipe": "form_answer_to_contact",
                "on": True,
                "match": {"form_id": "frm_2"},
                "covered_by": None,
            },
        }

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        slug = next(s for s, p in PORTS.items() if f":{p}" in url)
        if url.endswith("/links") and method == "GET":
            return 200, json.dumps({"links": list(self.links.values())}).encode()
        if "/links/" in url and method == "POST":
            link_id = url.rsplit("/links/", 1)[1].replace("%3A", ":")
            given = json.loads(body or b"{}")
            self.links[link_id].update(on=given["on"], covered_by=given["covered_by"])
            return 200, json.dumps(self.links[link_id]).encode()
        if "/actions/" not in url:
            return 200, b"{}"
        action = url.rsplit("/actions/", 1)[1]
        key = headers.get("Idempotency-Key", "")
        if key in self.done:
            return 200, json.dumps(self.done[key]).encode()
        given = json.loads(body or b"{}")
        self.calls.append((slug, action, given))
        result = {"id": f"x{len(self.calls)}", "status": "sent", "subscriber_id": "s1", "created": True}
        self.done[key] = result
        return 200, json.dumps(result).encode()

    def did(self, action: str) -> list[dict[str, Any]]:
        return [given for _, a, given in self.calls if a == action]


def install(settings: Settings, *manifests: dict[str, Any]) -> dict[str, str]:
    conn = connect(settings.database_path)
    creds = {}
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        owner_id = conn.execute("SELECT id FROM users").fetchone()["id"]
        for manifest in manifests:
            app_id = apps.register(
                conn, apps.Manifest.model_validate(manifest), f"http://127.0.0.1:{PORTS[manifest['slug']]}"
            )
            apps.enable(conn, account, app_id)
            creds[manifest["slug"]] = apps.new_credential(conn, app_id)
            row = conn.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
            apps.set_grant(conn, owner_id, row, "owner")
        conn.execute("UPDATE jobs SET status = 'done'")
    conn.close()
    return creds


@pytest.fixture
def hub(
    client: TestClient, owner: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> dict[str, Any]:
    fake = FakeApps()
    client.app.state.app_transport = fake  # type: ignore[attr-defined]
    runner = jobs.JobRunner(settings, fake, mailer=mailer)
    runner._housekept = datetime.max.replace(tzinfo=UTC)
    return {"fake": fake, "owner": owner, "runner": runner, "settings": settings, "creds": {}}


def add(hub: dict[str, Any], *manifests: dict[str, Any]) -> None:
    hub["creds"].update(install(hub["settings"], *manifests))


def send(
    client: TestClient, hub: dict[str, Any], slug: str, event_id: str, kind: str, data: dict[str, Any]
) -> None:
    response = client.post(
        f"/_hub/api/apps/{slug}/events",
        json={"account": OWNER["username"], "id": event_id, "type": kind, "data": data},
        headers={"Authorization": f"Bearer {hub['creds'][slug]}"},
    )
    assert response.status_code == 204, response.text


def settle(hub: dict[str, Any]) -> None:
    for _ in range(20):
        if not hub["runner"].tick(datetime.now(UTC)):
            return


def listed(client: TestClient) -> dict[str, dict[str, Any]]:
    response = client.get("/_hub/automations/recipes")
    assert response.status_code == 200, response.text
    return {r["id"]: r for r in response.json()["data"]}


def paid(source_app: str = "pages") -> dict[str, Any]:
    return {
        "invoice_id": "doc_7",
        "number": "INV-0007",
        "email": "sam@example.com",
        "total": "120.00",
        "currency": "AUD",
        "customer": {"name": "Sam Lee", "email": "sam@example.com"},
        "source": {"app": source_app, "id": "x", "name": "y"},
    }


# ----------------------------------------------------------------------------- done when


def test_website_sale_sends_one_receipt_even_when_invoice_paid_comes_twice(
    client: TestClient, hub: dict[str, Any]
) -> None:
    add(hub, LEDGER, CAMPAIGN)
    assert listed(client)["website_sale"]["available"]
    response = client.post("/_hub/automations/recipes/website_sale", json={}, headers=hub["owner"])
    assert response.status_code == 201, response.text
    made = response.json()
    assert made["recipe"] == "website_sale"
    assert [s["action"] for s in made["steps"]] == ["notification.send"]  # no Contact: matched by email

    send(client, hub, "ledger", "pay_1:doc_7", "invoice.paid", paid())
    send(client, hub, "ledger", "pay_1:doc_7", "invoice.paid", paid())  # Ledger said it twice
    settle(hub)
    receipts = hub["fake"].did("notification.send")
    assert len(receipts) == 1
    assert receipts[0]["to"] == "sam@example.com"
    assert "INV-0007" in receipts[0]["subject"]
    assert "120.00 AUD" in receipts[0]["text"]


def test_switching_on_form_answer_to_contact_switches_off_forms_own_link_when_agreed(
    client: TestClient, hub: dict[str, Any]
) -> None:
    add(hub, FORMS, CAMPAIGN)
    answers = {"form_id": "frm_1", "list_id": "lst_news"}
    preview = client.post(
        "/_hub/automations/recipes/form_answer_to_contact/preview",
        json={"answers": answers},
        headers=hub["owner"],
    )
    assert preview.status_code == 200, preview.text
    shown = preview.json()
    assert [link["id"] for link in shown["links"]] == ["campaign:frm_1"]  # only the chosen form's
    assert shown["try"]["runs"] is True
    assert shown["try"]["steps"][0]["input"]["list_id"] == "lst_news"
    assert hub["fake"].calls == []  # a preview calls no actions

    response = client.post(
        "/_hub/automations/recipes/form_answer_to_contact",
        json={"answers": answers, "switch_off": ["forms:campaign:frm_1"]},
        headers=hub["owner"],
    )
    assert response.status_code == 201, response.text
    link = hub["fake"].links["campaign:frm_1"]
    assert link["on"] is False
    assert link["covered_by"] == response.json()["name"]
    assert hub["fake"].links["campaign:frm_2"]["on"] is True  # another form's link is left alone

    send(client, hub, "forms", "sub_9", "response.received",
         {"response_id": "sub_9", "form_id": "frm_1", "form_name": "Newsletter signup", "name": "Sam Lee",
          "email": "sam@example.com", "consent": True})  # fmt: skip
    send(client, hub, "forms", "sub_10", "response.received",
         {"response_id": "sub_10", "form_id": "frm_1", "form_name": "Newsletter signup", "name": "Al",
          "email": "al@example.com", "consent": False})  # fmt: skip
    send(client, hub, "forms", "sub_11", "response.received",
         {"response_id": "sub_11", "form_id": "frm_2", "form_name": "Workshop", "name": "Jo",
          "email": "jo@example.com", "consent": True})  # fmt: skip
    settle(hub)
    assert [s["email"] for s in hub["fake"].did("list.subscribe")] == ["sam@example.com"]


def test_not_agreeing_leaves_the_link_on_but_tells_it(client: TestClient, hub: dict[str, Any]) -> None:
    add(hub, FORMS, CAMPAIGN)
    response = client.post(
        "/_hub/automations/recipes/form_answer_to_contact",
        json={"answers": {"form_id": "frm_1", "list_id": "lst_news"}},
        headers=hub["owner"],
    )
    assert response.status_code == 201, response.text
    link = hub["fake"].links["campaign:frm_1"]
    assert link["on"] is True
    assert link["covered_by"]


# ----------------------------------------------------------------------------- what's offered


def test_recipes_are_offered_only_with_their_apps(client: TestClient, hub: dict[str, Any]) -> None:
    add(hub, FORMS)
    shown = listed(client)
    assert not shown["form_answer_to_contact"]["available"]
    assert shown["form_answer_to_contact"]["why_not"] == "Needs Campaign"
    assert not shown["new_member"]["available"]
    refused = client.post(
        "/_hub/automations/recipes/form_answer_to_contact",
        json={"answers": {"form_id": "f", "list_id": "l"}},
        headers=hub["owner"],
    )
    assert refused.status_code == 422
    assert client.post("/_hub/automations/recipes/no_such", json={}, headers=hub["owner"]).status_code == 404


def test_without_campaign_the_receipt_is_ledgers_own_invoice_email(
    client: TestClient, hub: dict[str, Any]
) -> None:
    add(hub, LEDGER)
    response = client.post("/_hub/automations/recipes/website_sale", json={}, headers=hub["owner"])
    assert response.status_code == 201, response.text
    assert [(s["app"], s["action"]) for s in response.json()["steps"]] == [("ledger", "invoice.send")]


def test_a_bookings_invoice_is_booking_paid_not_website_sale(client: TestClient, hub: dict[str, Any]) -> None:
    add(hub, LEDGER, CAMPAIGN, BOOKINGS)
    for recipe in ("website_sale", "booking_paid"):
        assert (
            client.post(f"/_hub/automations/recipes/{recipe}", json={}, headers=hub["owner"]).status_code
            == 201
        )
    send(client, hub, "ledger", "pay_2:doc_8", "invoice.paid", paid("bookings"))
    send(client, hub, "ledger", "pay_3:doc_9", "invoice.paid", paid("pages"))
    settle(hub)
    assert len(hub["fake"].did("notification.send")) == 2  # one receipt each, never two for one invoice


def test_a_recipe_is_switched_on_once_unless_it_takes_answers(
    client: TestClient, hub: dict[str, Any]
) -> None:
    add(hub, LEDGER, CAMPAIGN, FORMS)
    assert (
        client.post("/_hub/automations/recipes/website_sale", json={}, headers=hub["owner"]).status_code
        == 201
    )
    again = client.post("/_hub/automations/recipes/website_sale", json={}, headers=hub["owner"])
    assert again.status_code == 409
    for form in ("frm_1", "frm_2"):
        response = client.post(
            "/_hub/automations/recipes/form_answer_to_contact",
            json={"answers": {"form_id": form, "list_id": "lst"}},
            headers=hub["owner"],
        )
        assert response.status_code == 201, response.text
    shown = listed(client)
    assert len(shown["form_answer_to_contact"]["automations"]) == 2
    assert len(shown["website_sale"]["automations"]) == 1


def test_answers_are_needed(client: TestClient, hub: dict[str, Any]) -> None:
    add(hub, FORMS, CAMPAIGN)
    response = client.post(
        "/_hub/automations/recipes/form_answer_to_contact",
        json={"answers": {"form_id": "frm_1"}},
        headers=hub["owner"],
    )
    assert response.status_code == 422
    assert "Which Campaign list" in response.text


def test_a_recipe_makes_an_ordinary_automation_that_can_be_changed(
    client: TestClient, hub: dict[str, Any]
) -> None:
    add(hub, LEDGER, CAMPAIGN)
    made = client.post("/_hub/automations/recipes/website_sale", json={}, headers=hub["owner"]).json()
    body = {
        "name": "My receipts",
        "trigger": made["trigger"],
        "steps": [{**made["steps"][0], "input": {**made["steps"][0]["input"], "subject": "Thanks!"}}],
    }
    changed = client.put(f"/_hub/automations/{made['id']}", json=body, headers=hub["owner"])
    assert changed.status_code == 200, changed.text
    assert changed.json()["recipe"] == "website_sale"
    assert changed.json()["steps"][0]["input"]["subject"] == "Thanks!"


def test_connect_your_apps_joins_the_checklist_with_two_apps(client: TestClient, hub: dict[str, Any]) -> None:
    def checklist() -> dict[str, bool]:
        items = client.get("/_hub/me/attention").json().get("checklist", [])
        return {i["key"]: i["done"] for i in items}

    add(hub, LEDGER)
    assert "connect" not in checklist()
    add(hub, CAMPAIGN)
    assert checklist().get("connect") is False
    client.post("/_hub/automations/recipes/website_sale", json={}, headers=hub["owner"])
    assert checklist().get("connect", True) is True


def test_every_recipe_is_built_from_real_shapes() -> None:
    for recipe in recipes.RECIPES:
        assert recipe.steps, recipe.id
        names = [s.name for s in recipe.steps]
        assert len(names) == len(set(names)), recipe.id
        for step in recipe.steps:
            assert step.instead_of is None or step.instead_of in names, recipe.id
