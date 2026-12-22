"""The business's look for email: the hub's own (invites, password resets) and the apps' email
the hub sends itself (appmail.py, when the account has no Campaign to brand it).

The same layout as Campaign's Notifications (campaign/transactional.py): a white card with the
accent colour along the top, the logo (or the business's name), the words, and the email footer,
business name and address underneath, all from Business > Branding and Profile. A line that's
just a link becomes a button. The plain text is kept as it is, for clients that want it.

The logos travel inside the email (cid:), not as links, so they show straight away: most mail
apps hold back pictures fetched from elsewhere until asked, and none show SVG, so an SVG logo is
drawn as a PNG. Each email comes light, and dark where the reader's mail app is dark
(prefers-color-scheme), with the logo for that background; with only one logo, it sits on a band
of its own colour in the other.
"""

from __future__ import annotations

import html
import logging
import re
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path

from studioapps.settings import Branding, Profile

from . import business
from .mailer import Email

log = logging.getLogger("studiohub")

DEFAULT_ACCENT = "#1f3a5f"
DATA_DIR: Path | None = None
"""The hub's data folder, where each account's logos are kept (set at start: configure)."""
_BRAND = re.compile(
    r"/_hub/brand/([a-z0-9-]{1,63})/((?:logo_light|logo_dark)-[0-9a-f]{12}\.(?:png|jpg|webp|svg))$"
)
_TYPES = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "svg": "image/svg+xml"}
DARK = {"page": "#111318", "card": "#1c1f26", "ink": "#e8e9ee", "muted": "#9aa0ad"}


def configure(data_dir: Path) -> None:
    global DATA_DIR
    DATA_DIR = data_dir


@dataclass(frozen=True, slots=True)
class Picture:
    """A picture carried in the email, shown where the HTML says cid:<cid>."""

    cid: str
    content: bytes
    content_type: str


_LINK = re.compile(r"^https?://\S+$")
_URL = re.compile(r"(https?://[^\s<]+)")


@dataclass(frozen=True, slots=True)
class Look:
    name: str
    accent: str = DEFAULT_ACCENT
    logo: str = ""
    """For light backgrounds."""
    footer: tuple[str, ...] = ()
    logo_dark: str = ""
    """For dark backgrounds."""


def look(conn: sqlite3.Connection, account_id: str, name: str = "") -> Look:
    branding: Branding = business.section(conn, account_id, "branding")
    profile: Profile = business.section(conn, account_id, "profile")
    shown = profile.trading_name or profile.business_name or name
    a = profile.address
    place = ", ".join(p for p in (a.city, a.region, a.postcode) if p)
    lines = [branding.email_footer, shown, a.line1, a.line2, place]
    return Look(
        name=shown,
        accent=branding.accent or DEFAULT_ACCENT,
        logo=branding.logo_light,
        footer=tuple(line.strip() for line in "\n".join(lines).splitlines() if line.strip()),
        logo_dark=branding.logo_dark,
    )


def carried(look: Look) -> tuple[Look, tuple[Picture, ...]]:
    """The look with its logos carried in the email (cid:), and the pictures to carry. A logo that
    can't be read is left out: the name shows instead, never a link mail apps hold back."""
    pictures: list[Picture] = []
    found: dict[str, str] = {}
    for kind in ("logo", "logo_dark"):
        picture = _picture(getattr(look, kind))
        if picture:
            pictures.append(picture)
        found[kind] = f"cid:{picture.cid}" if picture else ""
    return replace(look, logo=found["logo"], logo_dark=found["logo_dark"]), tuple(pictures)


def _picture(url: str) -> Picture | None:
    match = _BRAND.search(url.split("?", 1)[0]) if url else None
    if match is None or DATA_DIR is None:
        return None
    account, name = match.groups()
    path = DATA_DIR / account / "_hub" / "brand" / name
    try:
        data = path.read_bytes()
    except OSError:
        return None
    stem, ext = name.rsplit(".", 1)
    kind = _TYPES[ext]
    if ext == "svg":
        drawn = _svg_to_png(data)
        if drawn is None:
            return None
        data, kind = drawn, "image/png"
    return Picture(f"{stem.replace('_', '-')}@studiohub", data, kind)


def _svg_to_png(data: bytes) -> bytes | None:
    """An SVG logo as a PNG, about twice the size it's shown, for sharp screens."""
    try:
        import resvg_py

        return bytes(resvg_py.svg_to_bytes(svg_string=data.decode("utf-8"), height=120))
    except Exception as exc:  # a malformed SVG, or the drawing library missing
        log.warning("Couldn't draw the SVG logo as a picture: %s", exc)
        return None


def _top(look: Look, scheme: str, accent: str) -> str:
    own, other = (look.logo, look.logo_dark) if scheme == "light" else (look.logo_dark, look.logo)
    name_colour = accent if scheme == "light" else DARK["ink"]
    alt = html.escape(look.name, quote=True)
    style = "max-width:180px;max-height:60px;display:block;border:0"
    if own:
        return f'<img src="{html.escape(own, quote=True)}" alt="{alt}" style="{style}">'
    if other:
        band = "#1f2330" if scheme == "light" else "#ffffff"
        return (
            f'<div style="display:inline-block;padding:10px 14px;border-radius:8px;background:{band}">'
            f'<img src="{html.escape(other, quote=True)}" alt="{alt}" style="{style}"></div>'
        )
    if look.name:
        return (
            f'<p style="margin:0;font-size:18px;font-weight:700;color:{name_colour}">'
            f"{html.escape(look.name)}</p>"
        )
    return ""


def page(look: Look, text: str, body_html: str | None = None, button: str = "Open") -> str:
    """The HTML for an email: `body_html` when the sender wrote some, else made from `text`."""
    accent = html.escape(look.accent, quote=True)
    body = body_html or "".join(
        _paragraph(part, accent, button) for part in re.split(r"\n\s*\n", text.strip()) if part
    )
    light, dark = _top(look, "light", accent), _top(look, "dark", accent)
    top = (
        f'<div class="sa-light" style="margin:0 0 24px">{light}</div>'
        f'<div class="sa-dark" style="display:none;max-height:0;overflow:hidden;mso-hide:all">'
        f'<div style="margin:0 0 24px">{dark}</div></div>'
        if light
        else ""
    )
    footer = "<br>".join(html.escape(line) for line in look.footer)
    style = (
        "<style>:root{color-scheme:light dark;supported-color-schemes:light dark}"
        "@media (prefers-color-scheme: dark){"
        f".sa-page{{background:{DARK['page']}!important}}"
        f".sa-card{{background:{DARK['card']}!important;color:{DARK['ink']}!important}}"
        f".sa-foot{{color:{DARK['muted']}!important}}"
        ".sa-light{display:none!important}"
        ".sa-dark{display:block!important;max-height:none!important;overflow:visible!important}"
        "}</style>"
    )
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="light dark">'
        '<meta name="supported-color-schemes" content="light dark">'
        f"{style}</head>"
        '<body class="sa-page" style="margin:0;padding:24px 12px;background:#f3f4f6">'
        '<div class="sa-card" style="max-width:560px;margin:0 auto;padding:32px;'
        "background:#ffffff;color:#1f2933;"
        f"border-radius:10px;border-top:4px solid {accent};"
        'font-family:Helvetica,Arial,sans-serif;font-size:15px;line-height:1.55">'
        f"{top}{body}</div>"
        + (
            '<p class="sa-foot" style="max-width:560px;margin:16px auto 0;padding:0 32px;'
            "font-family:Helvetica,Arial,sans-serif;"
            f'font-size:12px;line-height:1.5;color:#6b7280">{footer}</p>'
            if footer
            else ""
        )
        + "</body></html>"
    )


def _paragraph(part: str, accent: str, button: str) -> str:
    stripped = part.strip()
    if _LINK.match(stripped):
        url = html.escape(stripped, quote=True)
        return (
            '<p style="margin:22px 0">'
            f'<a href="{url}" style="display:inline-block;padding:11px 22px;'
            f"background:{accent};color:#ffffff;"
            f'text-decoration:none;border-radius:8px;font-weight:600">{html.escape(button)}</a></p>'
            '<p style="margin:0 0 16px;font-size:12px;color:#6b7280;word-break:break-all">'
            f"{html.escape(stripped)}</p>"
        )
    words = html.escape(stripped).replace("\n", "<br>")
    words = _URL.sub(lambda m: f'<a href="{m.group(1)}" style="color:{accent}">{m.group(1)}</a>', words)
    return f'<p style="margin:0 0 16px">{words}</p>'


def branded(conn: sqlite3.Connection, account_id: str, email: Email, name: str = "") -> Email:
    """The email with an HTML part in the account's look, its logos carried inside it."""
    shown, pictures = carried(look(conn, account_id, name))
    return replace(email, html=page(shown, email.text, button=email.button), pictures=pictures)
