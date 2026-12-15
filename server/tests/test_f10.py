"""Iteration F10: one customer sign-in for the account, passed to apps on their customer paths."""

from __future__ import annotations

import json
from typing import Any

from fastapi.testclient import TestClient
from studioapps import customers

from studiohub import apps
from studiohub.config import Settings
from studiohub.db import connect, transaction
from tests.conftest import OWNER, CaptureMailer

GROUPS = {
    "slug": "groups",
    "name": "Groups",
    "version": "0.1.0",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "user", "name": "User"}],
    "default_role": "user",
    "customer_paths": ["/"],
}


def add_groups(settings: Settings) -> str:
    conn = connect(settings.database_path)
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        app_id = apps.register(conn, apps.Manifest.model_validate(GROUPS), "http://127.0.0.1:9301")
        apps.enable(conn, account, app_id)
        conn.execute("UPDATE jobs SET status = 'done'")
    conn.close()
    return str(account)


def gateway(client: TestClient, path: str, method: str = "GET", **headers: str) -> Any:
    return client.get(
        "/_hub/auth",
        headers={"X-Forwarded-Uri": path, "X-Forwarded-Method": method, "Accept": "text/html", **headers},
    )


def link_from(mailer: CaptureMailer, email: str) -> str:
    return mailer.last_link(email).lstrip("/")


def test_a_customer_signs_in_by_link_and_the_gateway_says_who_they_are(
    client: TestClient, owner: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    add_groups(settings)
    client.cookies.clear()
    page = client.get("/_hub/customer/sign-in", params={"next": "/groups/yoga"})
    assert page.status_code == 200 and "Acme Bakery" in page.text

    signed_out = gateway(client, "/groups/yoga")
    assert signed_out.status_code == 200 and signed_out.headers["X-Studio-Customer"] == ""  # public reading

    sent = client.post("/_hub/customer/sign-in", data={"email": "Sam@Example.com", "next": "/groups/yoga"})
    assert sent.status_code == 200 and "Check your email" in sent.text
    followed = client.get("/" + link_from(mailer, "Sam@Example.com"), follow_redirects=False)
    assert followed.status_code == 303 and followed.headers["location"] == "/groups/yoga"
    assert customers.COOKIE in followed.cookies or client.cookies.get(customers.COOKIE)

    me = client.get("/_hub/customer/me").json()
    assert me["email"] == "sam@example.com"
    allowed = gateway(client, "/groups/yoga")
    assert allowed.headers["X-Studio-Customer"] == me["id"]
    assert allowed.headers["X-Studio-Customer-Email"] == "sam@example.com"
    assert allowed.headers["X-Studio-User"] == ""  # a customer is never staff

    # Changes need the customer's token, as staff changes need theirs.
    assert gateway(client, "/groups/yoga/posts", "POST").status_code == 403
    ok = gateway(client, "/groups/yoga/posts", "POST", **{"X-CSRF-Token": me["csrf_token"]})
    assert ok.status_code == 200


def test_a_customer_session_never_opens_staff_pages(
    client: TestClient, owner: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    add_groups(settings)
    client.cookies.clear()
    client.post("/_hub/customer/sign-in", data={"email": "sam@example.com"})
    client.get("/" + link_from(mailer, "sam@example.com"))
    assert client.get("/_hub/session").json().get("user") is None
    assert client.get("/_hub/users").status_code == 401
    staff_app = gateway(client, "/mail/")  # not an app's customer path
    assert staff_app.status_code in (302, 404)


def test_a_staff_session_doesnt_make_a_customer(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    add_groups(settings)
    assert client.get("/_hub/customer/me").status_code == 401
    assert gateway(client, "/groups/").headers["X-Studio-Customer"] == ""


def test_passwords_and_the_wrong_one(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    account = add_groups(settings)
    conn = connect(settings.database_path)
    with transaction(conn):
        sam = customers.find_or_create(conn, account, "sam@example.com", "Sam")
        customers.set_password(conn, sam.id, "sam's long password")
    conn.close()
    client.cookies.clear()
    wrong = client.post(
        "/_hub/customer/sign-in", data={"email": "sam@example.com", "password": "nope nope nope"}
    )
    assert wrong.status_code == 401 and "Wrong email or password" in wrong.text
    right = client.post(
        "/_hub/customer/sign-in",
        data={"email": "sam@example.com", "password": "sam's long password", "next": "https://evil.example/"},
        follow_redirects=False,
    )
    assert right.status_code == 303 and right.headers["location"] == "/"  # never off-site
    assert client.get("/_hub/customer/me").json()["name"] == "Sam"
    out = client.post("/_hub/customer/sign-out", follow_redirects=False)
    assert out.status_code == 303
    assert client.get("/_hub/customer/me").status_code == 401


def test_an_apps_customers_join_with_their_passwords(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    account = add_groups(settings)
    store = __import__("sqlite3").connect(":memory:")
    store.row_factory = __import__("sqlite3").Row
    customers.ensure_schema(store)
    jo = customers.find_or_create(store, "", "jo@example.com", "Jo")
    customers.set_password(store, jo.id, "jo's own password")
    exported = json.dumps(customers.export_customers(store)).encode()

    def app(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
        assert url.endswith("/_studio/accounts/acme-bakery/customers/export")
        return 200, exported

    client.app.state.app_transport = app  # type: ignore[attr-defined]
    preview = client.post("/_hub/customers/import/groups", params={"dry_run": "true"}, headers=owner)
    assert preview.status_code == 200, preview.text
    assert preview.json()["added"] == 1
    done = client.post("/_hub/customers/import/groups", headers=owner)
    assert done.status_code == 200
    conn = connect(settings.database_path)
    assert customers.authenticate(conn, account, "jo@example.com", "jo's own password") is not None
    conn.close()
    assert OWNER["username"] == "acme-bakery"


# ----------------------------------------------------------------------------- bring in existing contacts


def _manifest(slug: str, name: str, actions: list[str]) -> dict[str, Any]:
    return {
        "slug": slug, "name": name, "version": "1.0.0", "contract": 2,
        "roles": [{"id": "owner", "name": "Owner"}], "default_role": "owner",
        "actions": [{"id": a, "name": a, "input": {"type": "object"}, "returns": []} for a in actions],
    }  # fmt: skip


PORTS = {"contact": 9311, "mail": 9312, "bookings": 9313, "forms": 9314}


def _install(settings: Settings, *manifests: dict[str, Any]) -> None:
    conn = connect(settings.database_path)
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        for m in manifests:
            app_id = apps.register(
                conn, apps.Manifest.model_validate(m), f"http://127.0.0.1:{PORTS[m['slug']]}"
            )
            apps.enable(conn, account, app_id)
        conn.execute("UPDATE jobs SET status = 'done'")
    conn.close()


class FakeContactWorld:
    """Contact keeps people by email; three apps list theirs, a page at a time."""

    def __init__(self) -> None:
        self.contacts: dict[str, dict[str, Any]] = {}
        self.linked: dict[str, dict[str, str]] = {}
        self.people = {
            "mail": [{"email": "sam@example.com", "name": "Sam"}, {"email": "jo@example.com", "name": ""}],
            "bookings": [{"email": "Sam@Example.com", "phone": "0400 000 000"}, {"email": "al@example.com"},
                         {"email": "not an email"}],
            "forms": [],
        }  # fmt: skip

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        slug = next(s for s, p in PORTS.items() if f":{p}" in url)
        action = url.rsplit("/actions/", 1)[1]
        given = json.loads(body or b"{}")
        assert headers.get("Idempotency-Key")
        if slug == "forms":
            return 503, b"down"
        if action == "people.list":
            start = int(given.get("after") or 0)
            page = self.people[slug][start : start + 1]  # one per page, so paging is tested
            more = start + 1 < len(self.people[slug])
            return 200, json.dumps({"people": page, "next": str(start + 1) if more else None}).encode()
        if action == "contact.upsert":
            created = given["email"] not in self.contacts
            known = self.contacts.setdefault(given["email"], {"contact_id": f"per_{len(self.contacts)}"})
            for k, v in given.items():
                known.setdefault(k, v)  # fills in blanks, never overwrites
            return 200, json.dumps({"contact_id": known["contact_id"], "created": created}).encode()
        if action == "people.link":
            self.linked[slug] = {x["email"]: x["contact_id"] for x in given["links"]}
            return 200, json.dumps({"linked": len(given["links"])}).encode()
        return 404, b"{}"


def test_bring_in_existing_contacts(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    world = FakeContactWorld()
    client.app.state.app_transport = world  # type: ignore[attr-defined]
    _install(settings, _manifest("mail", "Campaign", ["people.list", "people.link"]))
    refused = client.post("/_hub/contacts/bring-in", headers=owner)
    assert refused.status_code == 422 and "Install Contact" in refused.text

    _install(
        settings,
        _manifest("contact", "Contact", ["contact.upsert", "people.list"]),
        _manifest("bookings", "Bookings", ["people.list"]),
        _manifest("forms", "Forms", ["people.list"]),
    )
    shown = client.get("/_hub/contacts/bring-in").json()
    assert shown["contact_installed"] and {a["slug"] for a in shown["apps"]} == {"mail", "bookings", "forms"}

    started = client.post("/_hub/contacts/bring-in", headers=owner)
    assert started.status_code == 202, started.text
    latest = client.get("/_hub/contacts/bring-in").json()["latest"]
    assert latest["status"] == "done"
    assert set(world.contacts) == {"sam@example.com", "jo@example.com", "al@example.com"}  # one Sam, by email
    assert world.contacts["sam@example.com"]["phone"] == "0400 000 000"  # filled in from Bookings
    # Apps go by name: Bookings first, then Campaign, whose Sam is already there.
    assert latest["counts"]["bookings"] == {"people": 2, "added": 2, "updated": 0}
    assert latest["counts"]["mail"] == {"people": 2, "added": 1, "updated": 1}
    assert world.linked["mail"] == {"sam@example.com": "per_0", "jo@example.com": "per_2"}
    assert "bookings" not in world.linked  # it can't keep ids: it matches by email
    assert latest["problems"] and latest["problems"][0].startswith("Forms:")

    again = client.post("/_hub/contacts/bring-in", headers=owner)  # running it again changes nothing
    assert again.status_code == 202 and len(world.contacts) == 3
