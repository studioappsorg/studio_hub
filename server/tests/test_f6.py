"""Iteration F6, release 1: the automations engine (design §6).

Fake contract 2 apps answer the hub's action calls the way the real ones will: they keep
idempotency keys, and an action that leads to an event sends it back with `caused_by`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studiohub import accounts, apps, automations, jobs, placeholders, schemacheck, webhooks
from studiohub.config import Settings
from studiohub.db import connect, transaction
from tests.conftest import OWNER, CaptureMailer, sign_in

FORMS = {
    "slug": "forms",
    "name": "Forms",
    "version": "0.14.0",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "editor", "name": "Editor"}],
    "default_role": "editor",
    "events": [
        {
            "type": "response.received",
            "summary": "{name} answered {form_name}",
            "feed": True,
            "example": {
                "response_id": "res_1",
                "form_id": "frm_1",
                "form_name": "Newsletter signup",
                "name": "Sam Lee",
                "email": "Sam@Example.com",
                "consent": True,
            },
        }
    ],
    "actions": [
        {
            "id": "response.create",
            "name": "Add a response",
            "input": {"type": "object", "properties": {"email": {"type": "string"}}},
            "returns": ["response_id"],
        }
    ],
}
CAMPAIGN = {
    "slug": "mail",
    "name": "Campaign",
    "version": "0.14.0",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "editor", "name": "Editor"}],
    "default_role": "editor",
    "events": [{"type": "subscriber.subscribed", "example": {"email": "sam@example.com", "list_id": "l1"}}],
    "actions": [
        {
            "id": "list.subscribe",
            "name": "Add to a list",
            "input": {
                "type": "object",
                "required": ["list_id", "email"],
                "additionalProperties": False,
                "properties": {
                    "list_id": {"type": "string", "minLength": 1},
                    "email": {"type": "string", "format": "email"},
                    "name": {"type": "string"},
                },
            },
            "returns": ["subscriber_id", "created"],
        }
    ],
}
LEDGER = {
    "slug": "ledger",
    "name": "Ledger",
    "version": "0.15.0",
    "contract": 2,
    "roles": [
        {"id": "owner", "name": "Owner"},
        {"id": "bookkeeper", "name": "Bookkeeper"},
        {"id": "accountant", "name": "Accountant"},
    ],
    "default_role": "bookkeeper",
    "events": [{"type": "invoice.paid", "example": {"number": "INV-1", "total": 120}}],
    "actions": [
        {
            "id": "invoice.create",
            "name": "Create an invoice",
            "input": {"type": "object", "required": ["email"], "properties": {"email": {"type": "string"}}},
            "returns": ["invoice_id", "number"],
            "roles": ["owner", "bookkeeper"],
        }
    ],
}
PORTS = {"forms": 9101, "mail": 9102, "ledger": 9103}


def claims_of(headers: dict[str, str]) -> dict[str, Any]:
    body = headers["Authorization"].split(" ", 1)[1].split(".")[1]
    return dict(json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))))


class FakeApps:
    def __init__(self) -> None:
        self.down: set[str] = set()
        self.lose_reply: set[str] = set()
        """Do the action, then answer 503 as if the reply was lost."""
        self.refuse: set[str] = set()
        self.subscribers: dict[str, str] = {}
        self.done: dict[tuple[str, str], dict[str, Any]] = {}
        self.calls: list[dict[str, Any]] = []
        self.emitted: list[tuple[str, dict[str, Any]]] = []

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        slug = next(s for s, p in PORTS.items() if f":{p}" in url)
        if "/actions/" not in url:
            return 200, b"{}"
        action = url.rsplit("/actions/", 1)[1]
        given = json.loads(body or b"{}")
        call = {
            "app": slug,
            "action": action,
            "input": given,
            "key": headers.get("Idempotency-Key"),
            "claims": claims_of(headers),
        }
        self.calls.append(call)
        if slug in self.down:
            raise ConnectionRefusedError("Connection refused")
        if f"{slug}:{action}" in self.refuse:
            return 422, b'{"title": "That list doesn\'t exist"}'
        key = (slug, str(call["key"]))
        if key in self.done:
            return 200, json.dumps(self.done[key]).encode()
        run = call["claims"]["run"]
        if action == "list.subscribe":
            created = given["email"] not in self.subscribers
            self.subscribers.setdefault(given["email"], f"sub_{len(self.subscribers) + 1}")
            result: dict[str, Any] = {"subscriber_id": self.subscribers[given["email"]], "created": created}
            self.emitted.append(
                (
                    "mail",
                    {
                        "type": "subscriber.subscribed",
                        "caused_by": run,
                        "data": {"email": given["email"], "list_id": given["list_id"]},
                    },
                )
            )
        elif action == "response.create":
            result = {"response_id": f"res_{len(self.done) + 1}"}
            self.emitted.append(
                (
                    "forms",
                    {
                        "type": "response.received",
                        "caused_by": run,
                        "data": {"email": given.get("email"), "form_id": "frm_1", "consent": True},
                    },
                )
            )
        elif action == "invoice.create":
            result = {"invoice_id": "inv_1", "number": "INV-1"}
        else:
            return 404, b"{}"
        self.done[key] = result
        if slug in self.lose_reply:
            self.lose_reply.discard(slug)
            return 503, b"upstream timed out"
        return 200, json.dumps(result).encode()


class FakeWeb:
    def __init__(self) -> None:
        self.posts: list[tuple[str, bytes, dict[str, str]]] = []
        self.status = 200

    def __call__(self, url: str, body: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
        webhooks.check_url(url, hosted=True)
        self.posts.append((url, body, headers))
        return self.status, b'{"ok": true}'


@pytest.fixture
def hub(
    client: TestClient, owner: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> dict[str, Any]:
    fake, web = FakeApps(), FakeWeb()
    conn = connect(settings.database_path)
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        owner_id = conn.execute("SELECT id FROM users").fetchone()["id"]
        creds = {}
        for manifest in (FORMS, CAMPAIGN, LEDGER):
            app_id = apps.register(
                conn, apps.Manifest.model_validate(manifest), f"http://127.0.0.1:{PORTS[manifest['slug']]}"
            )
            apps.enable(conn, account, app_id)
            creds[manifest["slug"]] = apps.new_credential(conn, app_id)
            row = conn.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
            apps.set_grant(conn, owner_id, row, "owner")
        conn.execute("UPDATE jobs SET status = 'done'")  # provisioning isn't under test here
    conn.close()
    runner = jobs.JobRunner(settings, fake, mailer=mailer, webhook_poster=web)
    runner._housekept = datetime.max.replace(tzinfo=UTC)  # no backups or catalog checks in these tests
    return {
        "fake": fake,
        "web": web,
        "owner": owner,
        "owner_id": owner_id,
        "account": account,
        "creds": creds,
        "runner": runner,
        "settings": settings,
    }


def send_event(client: TestClient, hub: dict[str, Any], slug: str, body: dict[str, Any]) -> None:
    response = client.post(
        f"/_hub/api/apps/{slug}/events",
        json={"account": OWNER["username"], **body},
        headers={"Authorization": f"Bearer {hub['creds'][slug]}"},
    )
    assert response.status_code == 204, response.text


def answer(client: TestClient, hub: dict[str, Any], event_id: str = "res_1", **data: Any) -> None:
    body = {
        "response_id": event_id,
        "form_id": "frm_1",
        "form_name": "Newsletter signup",
        "name": "Sam Lee",
        "email": "Sam@Example.com",
        "consent": True,
        **data,
    }
    send_event(client, hub, "forms", {"id": event_id, "type": "response.received", "data": body})


def tick(hub: dict[str, Any], at: datetime | None = None) -> int:
    ran: int = hub["runner"].tick(at or datetime.now(UTC))
    return ran


def settle(client: TestClient, hub: dict[str, Any], at: datetime | None = None, rounds: int = 20) -> None:
    """Run steps and send the events they lead to, until nothing more happens."""
    for _ in range(rounds):
        busy = tick(hub, at)
        while hub["fake"].emitted:
            slug, event = hub["fake"].emitted.pop(0)
            send_event(client, hub, slug, event)
            busy += 1
        if not busy:
            return


SUBSCRIBE = {
    "name": "Form answer to Campaign",
    "trigger": {
        "app": "forms",
        "event": "response.received",
        "conditions": [{"field": "event.consent", "op": "equals", "value": True}],
    },
    "steps": [
        {
            "name": "subscribe",
            "app": "mail",
            "action": "list.subscribe",
            "input": {"list_id": "news", "email": "{{event.email | lower}}", "name": "{{event.name}}"},
        }
    ],
}


def create(client: TestClient, headers: dict[str, str], body: dict[str, Any], status: int = 201) -> Any:
    response = client.post("/_hub/automations", json=body, headers=headers)
    assert response.status_code == status, response.text
    return response.json()


def runs(client: TestClient, hub: dict[str, Any], **query: str) -> list[dict[str, Any]]:
    response = client.get("/_hub/automations/runs", params=query)
    assert response.status_code == 200, response.text
    data: list[dict[str, Any]] = response.json()["data"]
    return data


def run_detail(client: TestClient, run_id: str) -> dict[str, Any]:
    response = client.get(f"/_hub/automations/runs/{run_id}")
    assert response.status_code == 200, response.text
    detail: dict[str, Any] = response.json()
    return detail


def attention_keys(client: TestClient) -> list[str]:
    return [i["key"] for i in client.get("/_hub/me/attention").json()["items"]]


# ----------------------------------------------------------------------------- done when


def test_form_answer_subscribes_in_campaign_end_to_end(client: TestClient, hub: dict[str, Any]) -> None:
    automation = create(client, hub["owner"], SUBSCRIBE)
    assert automation["status"] == "on" and automation["author"] == OWNER["name"]

    answer(client, hub)
    answer(client, hub)  # the app sends it again after a timeout: still one run
    answer(client, hub, "res_2", consent=False)  # the condition doesn't hold
    settle(client, hub)

    [call] = hub["fake"].calls
    [run] = runs(client, hub)
    assert call["input"] == {"list_id": "news", "email": "sam@example.com", "name": "Sam Lee"}
    assert call["key"] == f"{run['id']}:1"
    assert call["claims"]["run"] == run["id"] and call["claims"]["automation"] == "Form answer to Campaign"
    assert call["claims"]["aud"] == "mail" and call["claims"]["sub"] == "studiohub"
    assert hub["fake"].subscribers == {"sam@example.com": "sub_1"}

    detail = run_detail(client, run["id"])
    assert detail["status"] == "done" and detail["event"]["data"]["form_id"] == "frm_1"
    assert detail["steps"][0]["output"] == {"subscriber_id": "sub_1", "created": True}
    assert detail["steps"][0]["input"]["email"] == "sam@example.com"


def test_campaign_stopped_mid_run_retries_then_completes_without_a_duplicate(
    client: TestClient, hub: dict[str, Any]
) -> None:
    create(client, hub["owner"], SUBSCRIBE)
    fake = hub["fake"]
    fake.down.add("mail")
    answer(client, hub)
    at = datetime.now(UTC)
    tick(hub, at)
    [run] = runs(client, hub)
    step = run_detail(client, run["id"])["steps"][0]
    assert run["status"] == "running" and step["status"] == "pending" and step["attempts"] == 1
    assert "Couldn't reach Campaign" in step["error"]

    # Back, and it subscribes, but the reply is lost on the way: the hub tries again...
    fake.down.clear()
    fake.lose_reply.add("mail")
    tick(hub, at + timedelta(seconds=jobs.BACKOFF[0] + 1))
    assert run_detail(client, run["id"])["steps"][0]["attempts"] == 2
    # ...with the same key, so Campaign hands back what it did instead of doing it again.
    tick(hub, at + timedelta(seconds=jobs.BACKOFF[0] + jobs.BACKOFF[1] + 2))
    assert run_detail(client, run["id"])["status"] == "done"
    assert [c["key"] for c in fake.calls] == [f"{run['id']}:1"] * 3
    assert fake.subscribers == {"sam@example.com": "sub_1"}


def test_a_failing_step_shows_in_needs_attention_and_retry_works_once_fixed(
    client: TestClient, hub: dict[str, Any]
) -> None:
    create(client, hub["owner"], SUBSCRIBE)
    hub["fake"].refuse.add("mail:list.subscribe")
    answer(client, hub)
    settle(client, hub)
    [run] = runs(client, hub, status="failed")
    assert run["status"] == "failed" and "Campaign said no (422)" in run["error"]
    assert "That list doesn't exist" in run["error"]
    assert len(hub["fake"].calls) == 1  # a refusal isn't retried by itself
    assert "automations-failed" in attention_keys(client)

    hub["fake"].refuse.clear()
    retried = client.post(f"/_hub/automations/runs/{run['id']}/steps/1/retry", headers=hub["owner"])
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "running"
    settle(client, hub)
    assert run_detail(client, run["id"])["status"] == "done"
    assert "automations-failed" not in attention_keys(client)
    assert (
        client.post(f"/_hub/automations/runs/{run['id']}/steps/1/retry", headers=hub["owner"]).status_code
        == 409
    )


def test_giving_up_after_the_back_off(client: TestClient, hub: dict[str, Any]) -> None:
    create(client, hub["owner"], SUBSCRIBE)
    hub["fake"].down.add("mail")
    answer(client, hub)
    at = datetime.now(UTC)
    for wait in (0, *jobs.BACKOFF):
        at += timedelta(seconds=wait + 1)
        tick(hub, at)
    [run] = runs(client, hub)
    assert run["status"] == "failed" and "Gave up after 9 tries" in run["error"]


def test_a_loop_between_two_automations_stops_at_depth_3(client: TestClient, hub: dict[str, Any]) -> None:
    create(client, hub["owner"], SUBSCRIBE)
    create(
        client,
        hub["owner"],
        {
            "name": "New subscriber back to Forms",
            "trigger": {"app": "mail", "event": "subscriber.subscribed"},
            "steps": [
                {
                    "name": "record",
                    "app": "forms",
                    "action": "response.create",
                    "input": {"email": "{{event.email}}"},
                }
            ],
        },
    )
    answer(client, hub)
    settle(client, hub)

    chain = sorted(runs(client, hub), key=lambda r: r["depth"])
    assert [(r["depth"], r["status"]) for r in chain] == [
        (1, "done"),
        (2, "done"),
        (3, "done"),
        (4, "stopped"),
    ]
    assert "setting each other off" in chain[3]["error"]
    assert [chain[i]["caused_by"] for i in range(4)] == [None, chain[0]["id"], chain[1]["id"], chain[2]["id"]]
    assert "automations-failed" in attention_keys(client)


def test_an_automation_set_off_by_its_own_step_stops_straight_away(
    client: TestClient, hub: dict[str, Any]
) -> None:
    create(
        client,
        hub["owner"],
        {
            "name": "Echo",
            "trigger": {"app": "forms", "event": "response.received"},
            "steps": [{"name": "again", "app": "forms", "action": "response.create", "input": {}}],
        },
    )
    answer(client, hub)
    settle(client, hub)
    statuses = sorted((r["depth"], r["status"]) for r in runs(client, hub))
    assert statuses == [(1, "done"), (2, "stopped")]


def test_an_admin_without_ledger_access_cant_save_a_ledger_step(
    client: TestClient, hub: dict[str, Any], settings: Settings
) -> None:
    conn = connect(settings.database_path)
    with transaction(conn):
        admin_id = accounts.create_user(
            conn,
            account_id=hub["account"],
            email="cy@example.com",
            name="Cy Admin",
            role="admin",
            password="cy's long password",
        )
        for slug in ("forms", "mail"):
            apps.set_grant(
                conn, admin_id, conn.execute("SELECT * FROM apps WHERE slug = ?", (slug,)).fetchone(), "owner"
            )
    conn.close()
    admin = sign_in(client, "cy@example.com", "cy's long password")
    with_ledger = {
        **SUBSCRIBE,
        "steps": [
            *SUBSCRIBE["steps"],
            {
                "name": "invoice",
                "app": "ledger",
                "action": "invoice.create",
                "input": {"email": "{{event.email}}"},
            },
        ],
    }
    refused = create(client, admin, with_ledger, status=422)
    assert refused["problems"] == ["Step 2 (invoice): your role in Ledger doesn't allow create an invoice"]
    create(client, admin, SUBSCRIBE)  # without the Ledger step it's fine

    catalog = client.get("/_hub/automations/catalog").json()
    ledger = next(a for a in catalog["apps"] if a["slug"] == "ledger")
    assert ledger["role"] is None and ledger["actions"][0]["allowed"] is False
    hub_actions = next(a for a in catalog["apps"] if a["slug"] == "hub")["actions"]
    assert {a["id"] for a in hub_actions} == {"email.send", "webhook.post", "wait", "notify"}


def test_roles_are_checked_again_when_it_runs(
    client: TestClient, hub: dict[str, Any], settings: Settings
) -> None:
    create(client, hub["owner"], SUBSCRIBE)
    conn = connect(settings.database_path)
    with transaction(conn):
        mail = conn.execute("SELECT id FROM apps WHERE slug = 'mail'").fetchone()["id"]
        apps.remove_grant(conn, hub["owner_id"], mail)
    conn.close()
    answer(client, hub)
    settle(client, hub)
    [run] = runs(client, hub)
    assert run["status"] == "failed" and hub["fake"].calls == []
    # Without Campaign they can't see what the run carried; the error itself is kept.
    assert run["hidden"] is True and run["error"].startswith("Details are hidden")
    conn = connect(settings.database_path)
    error = conn.execute("SELECT error FROM automation_runs").fetchone()["error"]
    conn.close()
    assert "no longer has a role" in error


# ----------------------------------------------------------------------------- guards


def test_pausing_one_or_all(client: TestClient, hub: dict[str, Any]) -> None:
    automation = create(
        client,
        hub["owner"],
        {
            **SUBSCRIBE,
            "steps": [
                {"name": "pause", "app": "hub", "action": "wait", "input": {"amount": 1, "unit": "minutes"}},
                *SUBSCRIBE["steps"],
            ],
        },
    )
    answer(client, hub)
    at = datetime.now(UTC)
    tick(hub, at)
    [run] = runs(client, hub)

    paused = client.post(f"/_hub/automations/{automation['id']}/pause", headers=hub["owner"])
    assert paused.json()["status"] == "paused"
    answer(client, hub, "res_2")  # ignored while paused
    tick(hub, at + timedelta(minutes=2))
    assert len(runs(client, hub)) == 1 and hub["fake"].calls == []  # the run waits at its next step

    client.post(f"/_hub/automations/{automation['id']}/resume", headers=hub["owner"])
    assert client.put("/_hub/automations/settings", json={"paused": True}, headers=hub["owner"]).json() == {
        "paused": True
    }
    assert "automations-paused" in attention_keys(client)
    tick(hub, at + timedelta(minutes=4))
    assert hub["fake"].calls == []
    client.put("/_hub/automations/settings", json={"paused": False}, headers=hub["owner"])
    tick(hub, at + timedelta(minutes=6))  # the wait ends...
    tick(hub, at + timedelta(minutes=6))  # ...and the next step runs
    assert run_detail(client, run["id"])["status"] == "done"
    history = client.get("/_hub/history", params={"kind": "automations"}).json()["data"]
    assert {e["action"] for e in history} >= {"automation.paused", "automations.paused", "automation.created"}


def test_at_most_500_runs_an_hour(
    client: TestClient, hub: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(automations, "RUNS_PER_HOUR", 2)
    create(client, hub["owner"], SUBSCRIBE)
    for i in range(3):
        answer(client, hub, f"res_{i}", email=f"p{i}@example.com")
    assert sorted(r["status"] for r in runs(client, hub)) == ["queued", "running", "running"]
    assert "automations-queued" in attention_keys(client)
    at = datetime.now(UTC)
    tick(hub, at)
    assert len(hub["fake"].calls) == 2
    tick(hub, at + timedelta(minutes=61))  # the third starts once the hour has room
    tick(hub, at + timedelta(minutes=61))
    assert sorted(r["status"] for r in runs(client, hub)) == ["done", "done", "done"]


# ----------------------------------------------------------------------------- the hub's own actions


def test_steps_use_earlier_steps_and_the_hubs_own_actions(
    client: TestClient, hub: dict[str, Any], settings: Settings
) -> None:
    made = create(
        client,
        hub["owner"],
        {
            "name": "Welcome",
            "trigger": {"app": "forms", "event": "response.received"},
            "steps": [
                *SUBSCRIBE["steps"],
                {"name": "hold", "app": "hub", "action": "wait", "input": {"amount": 2, "unit": "days"}},
                {
                    "name": "welcome",
                    "app": "hub",
                    "action": "email.send",
                    "input": {
                        "to": "{{event.email}}",
                        "subject": "Welcome, {{event.name | default: 'friend'}}",
                        "text": "You're {{steps.subscribe.subscriber_id}} since"
                        " {{event.occurred_at | date: '%d %b %Y'}}.",
                    },
                },
                {
                    "name": "tell",
                    "app": "hub",
                    "action": "notify",
                    "input": {"to": ["owners"], "text": "{{event.name}} joined the list", "link": "/mail/"},
                },
                {
                    "name": "crm",
                    "app": "hub",
                    "action": "webhook.post",
                    "input": {"url": "https://crm.example.com/hook"},
                },
            ],
        },
    )
    secret = made["secrets"]["crm"]
    assert secret.startswith("whsec_")
    assert "secret" not in json.dumps(client.get(f"/_hub/automations/{made['id']}").json())

    send_event(
        client,
        hub,
        "forms",
        {
            "id": "res_9",
            "type": "response.received",
            "occurred_at": "2026-12-06T03:00:00Z",
            "data": {"email": "kim@example.com", "name": "Kim"},
        },
    )
    at = datetime.now(UTC)
    tick(hub, at)
    tick(hub, at)
    [run] = runs(client, hub)
    hold = run_detail(client, run["id"])["steps"][1]
    assert hold["status"] == "waiting" and hold["output"]["until"].startswith(
        (at + timedelta(days=2)).date().isoformat()
    )

    for _ in range(4):
        tick(hub, at + timedelta(days=2, minutes=1))
    detail = run_detail(client, run["id"])
    assert detail["status"] == "done", detail
    assert detail["steps"][2]["input"]["text"] == "You're sub_1 since 06 Dec 2026."
    assert detail["steps"][2]["input"]["subject"] == "Welcome, Kim"
    conn = connect(settings.database_path)
    mail = conn.execute("SELECT to_addr, subject FROM mail_log").fetchone()
    conn.close()
    assert (mail["to_addr"], mail["subject"]) == ("kim@example.com", "Welcome, Kim")

    url, body, headers = hub["web"].posts[0]
    assert url == "https://crm.example.com/hook" and json.loads(body)["data"]["email"] == "kim@example.com"
    signed = hmac.new(secret.encode(), headers["X-Studio-Timestamp"].encode() + b"." + body, hashlib.sha256)
    assert headers["X-Studio-Signature"] == f"sha256={signed.hexdigest()}"
    assert headers["X-Studio-Delivery"] == f"{run['id']}:5"

    notice = next(
        i for i in client.get("/_hub/me/attention").json()["items"] if i["key"].startswith("notice:")
    )
    assert notice["title"] == "Kim joined the list" and notice["href"] == "/mail/"
    client.post(f"/_hub/me/attention/{notice['key']}/dismiss", json={"count": 0}, headers=hub["owner"])
    assert not any(k.startswith("notice:") for k in attention_keys(client))

    # Saving again keeps the webhook's secret.
    step_list = made["steps"]
    again = client.put(
        f"/_hub/automations/{made['id']}",
        json={"name": "Welcome!", "trigger": made["trigger"], "steps": step_list},
        headers=hub["owner"],
    )
    assert again.status_code == 200, again.text
    assert again.json()["secrets"] == {} and again.json()["name"] == "Welcome!"


def test_skip_carries_on_after_a_stopped_step(client: TestClient, hub: dict[str, Any]) -> None:
    create(
        client,
        hub["owner"],
        {
            **SUBSCRIBE,
            "steps": [
                *SUBSCRIBE["steps"],
                {
                    "name": "tell",
                    "app": "hub",
                    "action": "notify",
                    "input": {"to": ["admins"], "text": "Done"},
                },
            ],
        },
    )
    hub["fake"].refuse.add("mail:list.subscribe")
    answer(client, hub)
    settle(client, hub)
    [run] = runs(client, hub)
    assert (
        client.post(f"/_hub/automations/runs/{run['id']}/steps/2/skip", headers=hub["owner"]).status_code
        == 409
    )
    skipped = client.post(f"/_hub/automations/runs/{run['id']}/steps/1/skip", headers=hub["owner"])
    assert skipped.status_code == 200, skipped.text
    settle(client, hub)
    detail = run_detail(client, run["id"])
    assert [s["status"] for s in detail["steps"]] == ["skipped", "done"] and detail["status"] == "done"


def test_webhooks_only_reach_the_internet() -> None:
    post = webhooks.poster(hosted=True)
    for url in (
        "http://example.com/x",
        "https://127.0.0.1/x",
        "https://10.0.0.5/",
        "https://[::1]/",
        "https://169.254.169.254/latest/meta-data",
        "https://user:pw@example.com/",
    ):
        with pytest.raises(webhooks.WebhookError):
            post(url, b"{}", {})
    with pytest.raises(webhooks.WebhookError):
        webhooks.poster(hosted=False)("http://localhost:8080/", b"{}", {})


def test_a_private_webhook_address_stops_the_run(
    client: TestClient,
    hub: dict[str, Any],
    settings: Settings,
    mailer: CaptureMailer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A name that's only looked up when the step runs, and turns out to be private."""
    monkeypatch.setattr(webhooks.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.1.2.3", 80))])
    create(
        client,
        hub["owner"],
        {
            "name": "Hook",
            "trigger": {"app": "forms", "event": "response.received"},
            "steps": [
                {
                    "name": "hook",
                    "app": "hub",
                    "action": "webhook.post",
                    "input": {"url": "http://hooks.example.test/x"},
                }
            ],
        },
    )
    hub["runner"].webhook_poster = None  # the real, guarded one
    answer(client, hub)
    tick(hub)
    [run] = runs(client, hub)
    assert run["status"] == "failed" and "private network" in run["error"]


# ----------------------------------------------------------------------------- checks when saving


def test_saving_checks_inputs_placeholders_and_conditions(client: TestClient, hub: dict[str, Any]) -> None:
    bad = {
        "name": "Broken",
        "trigger": {
            "app": "forms",
            "event": "response.received",
            "conditions": [{"field": "event.form_id", "op": "equals"}],
        },
        "steps": [
            {
                "name": "subscribe",
                "app": "mail",
                "action": "list.subscribe",
                "input": {"email": "{{event.mail}}", "list": "x", "name": "{{steps.later.id}}"},
            },
            {
                "name": "later",
                "app": "mail",
                "action": "list.subscribe",
                "input": {"list_id": "{{steps.subscribe.nope}}", "email": "{{event.email | upper}}"},
            },
            {"name": "hold", "app": "hub", "action": "wait", "input": {"amount": 31, "unit": "days"}},
            {"name": "hook", "app": "hub", "action": "webhook.post", "input": {"url": "{{event.url}}"}},
            {"name": "x", "app": "pages", "action": "page.publish", "input": {}},
        ],
    }
    problems = create(client, hub["owner"], bad, status=422)["problems"]
    expected = [
        "Condition 1: needs a value to compare with",
        "Step 1 (subscribe): {{event.mail}}: the event has no 'mail'",
        "Step 1 (subscribe): {{steps.later.id}}: there's no earlier step called 'later'",
        "Step 1 (subscribe): list_id: is needed",
        "Step 1 (subscribe): list: isn't a field of this action",
        "Step 2 (later): Unknown filter 'upper': use default, lower or date",
        "Step 3 (hold): a wait can be 30 days at most",
        "Step 4 (hook): {{event.url}}: the event has no 'url'",
        "Step 4 (hook): the address must be written out, not a placeholder",
        "Step 5 (x): pages has no action 'page.publish'",
    ]
    assert problems == expected


def test_trigger_must_be_a_declared_event_of_an_app_you_can_open(
    client: TestClient, hub: dict[str, Any]
) -> None:
    problems = create(
        client, hub["owner"], {**SUBSCRIBE, "trigger": {"app": "forms", "event": "form.deleted"}}, status=422
    )["problems"]
    assert problems == ["Trigger: Forms doesn't report 'form.deleted'"]


def test_runs_are_kept_90_days(client: TestClient, hub: dict[str, Any], settings: Settings) -> None:
    create(client, hub["owner"], SUBSCRIBE)
    answer(client, hub)
    settle(client, hub)
    conn = connect(settings.database_path)
    with transaction(conn):
        assert automations.trim(conn, datetime.now(UTC) + timedelta(days=89)) == 0
        assert automations.trim(conn, datetime.now(UTC) + timedelta(days=91)) == 1
        assert conn.execute("SELECT COUNT(*) FROM automation_run_steps").fetchone()[0] == 0
    conn.close()


# ----------------------------------------------------------------------------- the small parts


def test_placeholders() -> None:
    context = {
        "event": {
            "id": "evt_1",
            "type": "invoice.paid",
            "occurred_at": "2026-12-05T10:42:00Z",
            "data": {
                "number": "INV-7",
                "total": 120.5,
                "customer": {"email": "Sam@X.com"},
                "lines": [{"n": 1}],
            },
        },
        "steps": {"contact": {"contact_id": "c_1"}},
    }
    render = placeholders.render
    assert render("{{event.total}}", context) == 120.5
    assert render("{{event.lines}}", context) == [{"n": 1}]
    assert render("{{ event.lines.0.n }}", context) == 1
    assert render("Invoice {{event.number}} ({{event.type}})", context) == "Invoice INV-7 (invoice.paid)"
    assert render("{{event.customer.email | lower}}", context) == "sam@x.com"
    assert render('{{event.nothing | default: "a | b"}}', context) == "a | b"
    assert render("{{event.occurred_at | date}}", context) == "2026-12-05"
    assert render(
        {"a": "{{event.nothing}}", "b": "x{{event.nothing}}y", "c": "{{steps.contact.contact_id}}"}, context
    ) == {"b": "xy", "c": "c_1"}
    for bad in ("{{event.x | upper}}", "{{secrets.x}}", "{{event}}", "{{event.x", '{{event.x | date: "%n"}}'):
        with pytest.raises(placeholders.PlaceholderError):
            placeholders.find(bad)
    with pytest.raises(placeholders.PlaceholderError):
        render("{{event.number | date}}", context)


def test_schema_checks() -> None:
    schema = CAMPAIGN["actions"][0]["input"]  # type: ignore[index]
    assert schemacheck.check({"list_id": "a", "email": "a@b.co"}, schema) == []
    assert schemacheck.check({"list_id": 5, "email": "nope"}, schema) == [
        "list_id: should be string",
        "email: isn't an email address",
    ]
    assert schemacheck.check(
        {"list_id": "{{event.x}}"}, schema, pending=lambda v: isinstance(v, str) and "{{" in v
    ) == ["email: is needed"]


def test_a_fault_in_matching_never_stops_events_arriving(
    client: TestClient, hub: dict[str, Any], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    create(client, hub["owner"], SUBSCRIBE)

    def broken(*args: Any, **kwargs: Any) -> list[str]:
        conn = args[0]
        conn.execute("UPDATE accounts SET automations_paused = 1")  # undone with the rest
        raise RuntimeError("bug")

    monkeypatch.setattr(automations, "on_event", broken)
    answer(client, hub)
    conn = connect(settings.database_path)
    assert conn.execute("SELECT COUNT(*) FROM events WHERE type = 'response.received'").fetchone()[0] == 1
    assert conn.execute("SELECT automations_paused FROM accounts").fetchone()[0] == 0
    conn.close()


# ----------------------------------------------------------------------------- release 3: the screen


def test_trying_with_a_sample_fills_in_each_step_and_calls_nothing(
    client: TestClient, hub: dict[str, Any]
) -> None:
    body = {
        **SUBSCRIBE,
        "steps": [
            *SUBSCRIBE["steps"],
            {
                "name": "invoice",
                "app": "ledger",
                "action": "invoice.create",
                "input": {"email": "{{event.email}}"},
            },
            {
                "name": "tell",
                "app": "hub",
                "action": "notify",
                "input": {"to": ["owners"], "text": "Invoice {{steps.invoice.number}} for {{event.name}}"},
            },
        ],
    }
    response = client.post("/_hub/automations/try", json=body, headers=hub["owner"])
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["example"] is True and result["runs"] is True and result["problems"] == []
    assert result["event"]["data"]["form_name"] == "Newsletter signup"
    assert result["conditions"] == [
        {"field": "event.consent", "op": "equals", "value": True, "actual": True, "holds": True}
    ]
    subscribe, invoice, tell = result["steps"]
    assert subscribe["input"] == {"list_id": "news", "email": "sam@example.com", "name": "Sam Lee"}
    assert subscribe["action_name"] == "Add to a list"
    assert invoice["input"] == {"email": "Sam@Example.com"}
    assert tell["input"]["text"] == "Invoice [number from invoice] for Sam Lee"
    assert hub["fake"].calls == [] and runs(client, hub) == []
    assert client.get("/_hub/automations").json()["data"] == []


def test_trying_shows_conditions_that_dont_hold_and_problems(client: TestClient, hub: dict[str, Any]) -> None:
    body = {
        **SUBSCRIBE,
        "trigger": {
            **SUBSCRIBE["trigger"],
            "conditions": [{"field": "event.form_id", "op": "equals", "value": "frm_9"}],
        },
        "steps": [
            {
                "name": "subscribe",
                "app": "mail",
                "action": "list.subscribe",
                "input": {"email": "{{event.nope}}"},
            }
        ],
    }
    result = client.post("/_hub/automations/try", json=body, headers=hub["owner"]).json()
    assert result["runs"] is False
    assert result["conditions"][0]["actual"] == "frm_1" and result["conditions"][0]["holds"] is False
    assert any("no 'nope'" in p for p in result["problems"])
    assert any("list_id" in p for p in result["problems"])
    assert result["steps"][0]["input"] == {}


def test_a_tick_box_condition_takes_yes_or_no(client: TestClient, hub: dict[str, Any]) -> None:
    for wanted, holds in (("yes", True), ("Yes", True), ("no", False), ("true", True), (True, True)):
        body = {
            **SUBSCRIBE,
            "trigger": {
                **SUBSCRIBE["trigger"],
                "conditions": [{"field": "event.consent", "op": "equals", "value": wanted}],
            },
        }
        result = client.post("/_hub/automations/try", json=body, headers=hub["owner"]).json()
        assert result["runs"] is holds, wanted


@pytest.mark.parametrize(
    "url", ["http://10.0.0.1/hook", "https://127.0.0.1/", "http://[::1]/", "http://localhost/x"]
)
def test_a_webhook_written_as_a_private_address_cant_be_saved(
    client: TestClient, hub: dict[str, Any], url: str
) -> None:
    body = {
        **SUBSCRIBE,
        "steps": [{"name": "post", "app": "hub", "action": "webhook.post", "input": {"url": url}}],
    }
    problems = create(client, hub["owner"], body, 422)["problems"]
    assert problems == ["Step 1 (post): the address must be on the internet, not a private or local one"]
