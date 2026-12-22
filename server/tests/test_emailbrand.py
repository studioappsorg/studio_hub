"""The hub's emails in the business's look (emailbrand.py)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from studiohub import business, emailbrand
from studiohub.config import Settings
from studiohub.db import connect, transaction
from studiohub.mailer import Email, _message
from tests.conftest import CaptureMailer


def _brand(settings: Settings, **branding: str) -> str:
    conn = connect(settings.database_path)
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        business.save(
            conn,
            account,
            "branding",
            {"accent": "#c2410c", "email_footer": "Thanks for being with us.", **branding},
            None,
        )
        business.save(
            conn, account, "profile",
            {"business_name": "Northbeam Studio Pty Ltd", "trading_name": "Northbeam",
             "address": {"line1": "12 Hay St", "city": "Perth", "region": "WA", "postcode": "6000"}},
            None,
        )  # fmt: skip
    conn.close()
    return str(account)


PNG = b"\x89PNG\r\n\x1a\nlogo"


def _logo(settings: Settings, name: str, data: bytes) -> str:
    """A logo file where the hub keeps it, and its address."""
    folder = settings.data_dir / "acme" / "_hub" / "brand"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(data)
    return f"https://hub.example.com/_hub/brand/acme/{name}"


def test_an_invite_is_in_the_business_look(
    client: TestClient, owner: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    _brand(settings, logo_light=_logo(settings, "logo_light-0123456789ab.png", PNG))
    assert (
        client.post("/_hub/users", json={"email": "bo@example.com", "name": "Bo"}, headers=owner).status_code
        == 201
    )
    email = next(e for e in reversed(mailer.sent) if e.to == "bo@example.com")
    assert email.html is not None
    page = email.html
    assert "border-top:4px solid #c2410c" in page
    # The logo travels in the email, so mail apps show it without fetching it.
    assert 'src="cid:logo-light-0123456789ab@studiohub"' in page and "hub.example.com/_hub/brand" not in page
    assert ">Choose a password</a>" in page  # the link line is a button
    assert "Thanks for being with us.<br>Northbeam<br>12 Hay St<br>Perth, WA, 6000" in page
    assert "/invite/" in email.text and "<" not in email.text  # the plain text is kept as it was

    message = _message(settings, email)
    assert message.get_content_type() == "multipart/alternative"
    assert [p.get_content_type() for p in message.iter_parts()] == ["text/plain", "multipart/related"]
    picture = next(p for p in message.walk() if p.get_content_type() == "image/png")
    assert picture["Content-ID"] == "<logo-light-0123456789ab@studiohub>"
    assert picture.get_payload(decode=True) == PNG


def test_an_svg_logo_is_drawn_as_a_png_and_words_are_escaped(
    settings: Settings, client: TestClient, owner: dict[str, str]
) -> None:
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="50">'
        b'<rect width="200" height="50" fill="#c2410c"/></svg>'
    )
    account = _brand(settings, logo_light=_logo(settings, "logo_light-0123456789ab.svg", svg))
    conn = connect(settings.database_path)
    email = emailbrand.branded(
        conn, account, Email(to="a@example.com", subject="Hi", text="<b>Tom & Jerry</b>")
    )
    conn.close()
    assert email.html is not None
    assert 'src="cid:logo-light-0123456789ab@studiohub"' in email.html
    assert email.pictures[0].content_type == "image/png" and email.pictures[0].content.startswith(b"\x89PNG")
    assert "&lt;b&gt;Tom &amp; Jerry&lt;/b&gt;" in email.html


def test_light_and_dark_each_with_its_logo(
    settings: Settings, client: TestClient, owner: dict[str, str]
) -> None:
    account = _brand(
        settings,
        logo_light=_logo(settings, "logo_light-0123456789ab.png", PNG),
        logo_dark=_logo(settings, "logo_dark-0123456789ab.png", PNG + b"dark"),
    )
    conn = connect(settings.database_path)
    email = emailbrand.branded(conn, account, Email(to="a@example.com", subject="Hi", text="Hello"))
    conn.close()
    page = email.html or ""
    assert "prefers-color-scheme: dark" in page
    dark = page[page.index('class="sa-dark"') :]
    assert 'src="cid:logo-dark-0123456789ab@studiohub"' in dark and len(email.pictures) == 2


def test_a_logo_that_cant_be_read_gives_way_to_the_name(
    settings: Settings, client: TestClient, owner: dict[str, str]
) -> None:
    account = _brand(
        settings, logo_light="https://hub.example.com/_hub/brand/acme/logo_light-0123456789ab.png"
    )
    conn = connect(settings.database_path)
    email = emailbrand.branded(conn, account, Email(to="a@example.com", subject="Hi", text="Hello"))
    conn.close()
    assert "<img" not in (email.html or "") and ">Northbeam</p>" in (email.html or "")


def test_without_branding_it_uses_the_account_name(
    settings: Settings, client: TestClient, owner: dict[str, str]
) -> None:
    conn = connect(settings.database_path)
    account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
    page = emailbrand.page(emailbrand.look(conn, account, "Acme"), "Hello")
    conn.close()
    assert f"border-top:4px solid {emailbrand.DEFAULT_ACCENT}" in page and ">Acme</p>" in page


def test_an_app_that_starts_using_branding_is_sent_it(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    from studiohub import apps

    inbox = {
        "slug": "inbox", "name": "Inbox", "version": "0.28.0", "contract": 1,
        "roles": [{"id": "owner", "name": "Owner"}], "default_role": "owner", "port": 8080,
        "uses_settings": ["profile", "sending"],
    }  # fmt: skip
    conn = connect(settings.database_path)
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        app_id = apps.register(conn, apps.Manifest.model_validate(inbox), "http://127.0.0.1:9010")
        apps.enable(conn, account, app_id)
        conn.execute("DELETE FROM jobs")
        apps.register(
            conn,
            apps.Manifest.model_validate(
                {**inbox, "version": "0.29.0", "uses_settings": ["profile", "sending", "branding"]}
            ),
            "http://127.0.0.1:9010",
        )
    kinds = [r["type"] for r in conn.execute("SELECT type FROM jobs WHERE app_id = ?", (app_id,))]
    conn.close()
    assert kinds == ["settings"]  # sent, without asking for Inbox's own values again
