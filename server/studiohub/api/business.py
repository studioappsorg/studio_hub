"""/_hub/account/settings/…, /_hub/account/sending/… and /_hub/brand/…: the Business screens
(design §5, §14).

Owners change every section; admins only the sections the owner allows (sending and tax are
owner-only to start with). Everyone else can't open them: the rule is checked here on every
call, not only by hiding the screens (design §3.5).
"""

from __future__ import annotations

import hashlib
import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field
from studioapps.mail import MailError, Message
from studioapps.settings import SECTIONS, defaults_for_country, public_view

from .. import appmail, apps, audit, business
from ..config import Settings
from ..db import now, transaction
from ..deps import Admin, Db, Owner
from ..errors import ProblemError
from ..schemas import Strict
from ..tenancy import account_url

router = APIRouter(tags=["Business"])

SectionName = Annotated[str, Field(pattern=r"^[a-z]+$")]
BRAND_KINDS = ("logo_light", "logo_dark", "icon")
BRAND_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/svg+xml": "svg"}
BRAND_MAX = 1024 * 1024
_SVG_ACTIVE = re.compile(rb"<script|\son[a-z]+\s*=|javascript:|<foreignObject|<iframe|<embed", re.I)


def _problem(exc: business.SettingsError) -> ProblemError:
    errors = [{"location": path, "message": msg} for path, msg in exc.fields.items()]
    return ProblemError(422, "validation", str(exc), "See `errors` for each problem.", errors=errors)


def _section_or_404(name: str) -> str:
    if name not in SECTIONS:
        raise ProblemError(404, "not-found", "No such settings section", None)
    return name


def _may_edit(conn: Db, admin: Admin, name: str) -> None:
    if not business.can_edit(conn, admin, name):
        owner = conn.execute(
            "SELECT u.name, u.email FROM users u JOIN account_roles r ON r.user_id = u.id"
            " WHERE u.account_id = ? AND r.role = 'owner'",
            (admin.account_id,),
        ).fetchone()
        who = (owner["name"] or owner["email"]) if owner else "the owner"
        raise ProblemError(403, "forbidden", "Only owners can change this", f"Ask {who}.")


def _view(conn: Db, admin: Admin, settings: Settings) -> dict[str, Any]:
    have = business.stored(conn, admin.account_id)
    using = business.used_by(conn, admin.account_id)
    sections = {}
    for name in SECTIONS:
        value = business.section(conn, admin.account_id, name)
        sections[name] = {
            "label": business.SECTION_NAMES[name],
            "value": public_view(name, value),
            "set": name in have,
            "updated_at": have[name]["updated_at"] if name in have else None,
            "can_edit": business.can_edit(conn, admin, name),
            "used_by": using[name],
        }
    sending = business.section(conn, admin.account_id, "sending")
    return {
        "version": business.version(conn, admin.account_id),
        "sections": sections,
        "admin_areas": business.admin_areas(conn, admin.account_id),
        "role_apps": business.role_apps(conn, admin.account_id),
        "sending_ready": sending.ready,
        "relay_available": bool(settings.relay_host),
        "hosted": settings.hosted,
        "apps_sending": [
            {
                "slug": app["slug"],
                "name": app["name"],
                "through_hub": business.mail_through_hub(conn, admin.account_id, app["id"]),
            }
            for app in apps.account_apps(conn, admin.account_id)
            if "sending" in apps.manifest_of(app).uses_settings
        ],
        "offers": len(business.open_offers(conn, admin.account_id)),
    }


@router.get("/account/settings", summary="The business's details, every section")
def get_settings(request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    """Secrets come back blank, with `…_set` saying whether one is saved."""
    return _view(conn, admin, request.app.state.settings)


@router.get("/account/settings/defaults/{country}", summary="Starting values for a country")
def country_defaults(
    country: Annotated[str, Field(pattern=r"^[A-Za-z]{2}$")], admin: Admin
) -> dict[str, Any]:
    return defaults_for_country(country)


@router.put("/account/settings/{name}", summary="Change one section")
def put_section(name: str, body: dict[str, Any], request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    """Apps that use the section get it within seconds. A secret left blank keeps the saved one."""
    _section_or_404(name)
    _may_edit(conn, admin, name)
    with transaction(conn):
        try:
            business.save(conn, admin.account_id, name, body, admin.user_id)
        except business.SettingsError as exc:
            raise _problem(exc) from exc
        audit.note(
            conn, request, admin, "settings", f"business.{name}",
            f"Changed {business.SECTION_NAMES[name].lower()}", target_type="settings", target_id=name,
            in_transaction=True,
        )  # fmt: skip
    return _view(conn, admin, request.app.state.settings)


@router.put("/account/settings-admins", summary="Which areas admins may change")
def put_admin_areas(body: dict[str, bool], request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    with transaction(conn):
        try:
            chosen = business.set_admin_areas(conn, owner.account_id, body)
        except business.SettingsError as exc:
            raise _problem(exc) from exc
        allowed = [business.SECTION_NAMES[s].lower() for s, ok in chosen.items() if ok]
        audit.note(
            conn, request, owner, "settings", "business.admin_areas",
            "Admins may now change " + (", ".join(allowed) or "nothing in Business"), in_transaction=True,
        )  # fmt: skip
    return _view(conn, owner, request.app.state.settings)


# --------------------------------------------------------------------------- logos


def _brand_dir(settings: Settings, username: str) -> Any:
    return settings.data_dir / username / "_hub" / "brand"


@router.post("/account/settings/branding/{kind}", summary="Upload a logo or icon")
async def upload_brand(kind: str, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    """The file is the request body, with its Content-Type: PNG, JPEG, WebP or SVG, up to 1 MB.
    It's served publicly, so emails and websites can show it."""
    if kind not in BRAND_KINDS:
        raise ProblemError(404, "not-found", "No such logo", None)
    _may_edit(conn, admin, "branding")
    kind_of = request.headers.get("content-type", "").split(";")[0].strip().lower()
    ext = BRAND_TYPES.get(kind_of)
    if ext is None:
        raise ProblemError(415, "file-type", "Use a PNG, JPEG, WebP or SVG file", None)
    data = await request.body()
    if not data:
        raise ProblemError(422, "empty", "That file is empty", None)
    if len(data) > BRAND_MAX:
        raise ProblemError(413, "too-big", "That file is over 1 MB", "Make it smaller and try again.")
    if ext == "svg" and _SVG_ACTIVE.search(data):
        raise ProblemError(
            422, "svg-script", "That SVG contains scripts or links", "Export it again as plain SVG."
        )
    settings: Settings = request.app.state.settings
    account = conn.execute("SELECT * FROM accounts WHERE id = ?", (admin.account_id,)).fetchone()
    folder = _brand_dir(settings, account["username"])
    folder.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(data).hexdigest()[:12]
    for old in folder.glob(f"{kind}-*"):
        old.unlink()
    name = f"{kind}-{digest}.{ext}"
    (folder / name).write_bytes(data)
    address = f"{account_url(settings, account)}/_hub/brand/{account['username']}/{name}"
    with transaction(conn):
        value = business.section(conn, admin.account_id, "branding").model_dump(mode="json")
        value[kind] = address
        business.save(conn, admin.account_id, "branding", value, admin.user_id)
        words = {"logo_light": "the logo", "logo_dark": "the logo for dark backgrounds", "icon": "the icon"}
        audit.note(
            conn, request, admin, "settings", "business.branding", f"Uploaded {words[kind]}",
            target_type="settings", target_id="branding", in_transaction=True,
        )  # fmt: skip
    return _view(conn, admin, settings)


@router.delete("/account/settings/branding/{kind}", summary="Remove a logo or icon")
def remove_brand(kind: str, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    if kind not in BRAND_KINDS:
        raise ProblemError(404, "not-found", "No such logo", None)
    _may_edit(conn, admin, "branding")
    settings: Settings = request.app.state.settings
    account = conn.execute("SELECT username FROM accounts WHERE id = ?", (admin.account_id,)).fetchone()
    for old in _brand_dir(settings, account["username"]).glob(f"{kind}-*"):
        old.unlink()
    with transaction(conn):
        value = business.section(conn, admin.account_id, "branding").model_dump(mode="json")
        value[kind] = ""
        business.save(conn, admin.account_id, "branding", value, admin.user_id)
    return _view(conn, admin, settings)


@router.get("/brand/{account}/{name}", include_in_schema=False)
def brand_file(account: str, name: str, request: Request) -> Response:
    """Logos and icons, public, so emails and websites can link to them (design §5.2)."""
    if not re.fullmatch(r"[a-z0-9-]{1,63}", account) or not re.fullmatch(
        r"(logo_light|logo_dark|icon)-[0-9a-f]{12}\.(png|jpg|webp|svg)", name
    ):
        raise ProblemError(404, "not-found", "Not found", None)
    settings: Settings = request.app.state.settings
    path = _brand_dir(settings, account) / name
    if not path.is_file():
        raise ProblemError(404, "not-found", "Not found", None)
    media = {v: k for k, v in BRAND_TYPES.items()}[name.rsplit(".", 1)[1]]
    headers = {
        "Cache-Control": "public, max-age=31536000, immutable",  # the name changes with the file
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        "Cross-Origin-Resource-Policy": "cross-origin",
    }
    return Response(path.read_bytes(), media_type=media, headers=headers)


# --------------------------------------------------------------------------- joining (§5.4)


@router.get("/account/settings/offers", summary="Details apps already had, waiting for a decision")
def offers(conn: Db, admin: Admin) -> dict[str, Any]:
    return {"data": business.open_offers(conn, admin.account_id)}


class UseOffer(Strict):
    use: Annotated[list[Annotated[str, Field(max_length=100)]], Field(max_length=200)]
    """Fields to take from the app, like "profile.business_name". Everything else stays."""


@router.post("/account/settings/offers/{offer_id}", summary="Use some of an app's details")
def use_offer(offer_id: str, body: UseOffer, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    with transaction(conn):
        app = conn.execute(
            "SELECT a.name FROM settings_offers o JOIN apps a ON a.id = o.app_id WHERE o.id = ?", (offer_id,)
        ).fetchone()
        try:
            changed = business.use_offer(conn, admin.account_id, offer_id, body.use, admin)
        except business.SettingsError as exc:
            raise ProblemError(409, "offer", str(exc), None) from exc
        if changed:
            audit.note(
                conn, request, admin, "settings", "business.joined",
                f"Used {app['name'] if app else 'an app'}'s details for "
                + ", ".join(business.SECTION_NAMES[s].lower() for s in changed),
                in_transaction=True,
            )  # fmt: skip
    return {"data": business.open_offers(conn, admin.account_id), "changed": changed}


@router.delete("/account/settings/offers/{offer_id}", status_code=204, summary="Keep the hub's details")
def dismiss_offer(offer_id: str, conn: Db, admin: Admin) -> Response:
    with transaction(conn):
        business.dismiss_offer(conn, admin.account_id, offer_id, admin)
    return Response(status_code=204)


# --------------------------------------------------------------------------- sending


class TestSend(Strict):
    to: Annotated[str | None, Field(max_length=320)] = None


@router.post("/account/sending/test", summary="Send a test email with the account's sending")
def send_test(body: TestSend, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    """Sent straight away, to you unless you give another address, so you see the result now."""
    _may_edit(conn, admin, "sending")
    settings: Settings = request.app.state.settings
    sending = business.section(conn, admin.account_id, "sending")
    if not sending.ready:
        raise ProblemError(
            409, "not-set-up", "Fill in how email is sent first", "Save Sending, then send a test."
        )
    profile = business.section(conn, admin.account_id, "profile")
    name = profile.trading_name or profile.business_name or "your business"
    message = appmail.addressed(
        Message(
            to=body.to or admin.email,
            subject=f"Test email from {name}",
            text=f"This test came from StudioHub, sent the way {name}'s apps will send email.\n\n"
            "If you can read this, sending works.",
        ),
        sending,
        profile,
    )
    factory = getattr(request.app.state, "mail_sender_factory", None) or appmail.sender_for
    try:
        factory(sending, settings).send(message)
    except MailError as exc:
        return {"sent": False, "error": str(exc)}
    audit.note(
        conn, request, admin, "settings", "business.sending_test", f"Sent a test email to {message.to}"
    )
    return {"sent": True, "to": message.to}


@router.get("/account/sending/log", summary="Emails apps sent through the hub")
def mail_log(
    conn: Db,
    admin: Admin,
    status: Annotated[Literal["waiting", "sent", "failed"] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    data, total = appmail.entries(conn, admin.account_id, status, limit, offset)
    return {"data": data, "total": total}


@router.post("/account/sending/log/{mail_id}/retry", summary="Try a failed email again")
def retry_mail(mail_id: str, conn: Db, admin: Admin) -> dict[str, Any]:
    with transaction(conn):
        done = conn.execute(
            "UPDATE mail_log SET status = 'waiting', next_attempt_at = ?, attempts = 0, dismissed_at = NULL"
            " WHERE id = ? AND account_id = ? AND status = 'failed' AND message != '{}'",
            (now(), mail_id, admin.account_id),
        ).rowcount
    if not done:
        raise ProblemError(404, "not-found", "No failed email with that id", None)
    return {"status": "waiting"}


@router.post("/account/sending/log/dismiss", summary="Clear failed emails from Needs attention")
def dismiss_failures(conn: Db, admin: Admin) -> dict[str, Any]:
    with transaction(conn):
        cleared = conn.execute(
            "UPDATE mail_log SET dismissed_at = ? WHERE account_id = ? AND status = 'failed'"
            " AND dismissed_at IS NULL",
            (now(), admin.account_id),
        ).rowcount
    return {"cleared": cleared}


class AppSending(Strict):
    through_hub: bool


@router.put("/account/sending/apps/{slug}", summary="Send one app's email through the hub, or its own setup")
def app_sending(slug: str, body: AppSending, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    _may_edit(conn, admin, "sending")
    app = apps.app_by_slug(conn, admin.account_id, slug)
    if app is None:
        raise ProblemError(404, "not-found", "That app isn't used here", None)
    with transaction(conn):
        conn.execute(
            "UPDATE account_apps SET own_sending = ? WHERE account_id = ? AND app_id = ?",
            (int(not body.through_hub), admin.account_id, app["id"]),
        )
        business.changed(conn, admin.account_id, ["sending"])
        audit.note(
            conn, request, admin, "settings", "business.app_sending",
            f"{app['name']} now sends email "
            + ("through StudioHub" if body.through_hub else "with its own setup"),
            in_transaction=True,
        )  # fmt: skip
    return _view(conn, admin, request.app.state.settings)
