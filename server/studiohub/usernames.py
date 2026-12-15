"""Account usernames: the subdomain on hosted plans and the data folder name everywhere.

Rules: lowercase letters, digits and hyphens; starts with a letter; 3 to 40 characters;
no leading, trailing or double hyphens; not a reserved word or an app's name.
"""

from __future__ import annotations

import re
import unicodedata

MIN_LENGTH, MAX_LENGTH = 3, 40
_PATTERN = re.compile(r"^[a-z](?:[a-z0-9]|-(?!-))*[a-z0-9]$")

RESERVED = frozenset(
    {
        # Infrastructure and common subdomains
        "www", "manage", "id", "api", "admin", "app", "apps", "status", "help", "support", "billing",
        "hub", "studiohub", "studio", "studioapps", "getstudioapps", "mail", "start", "signup",
        "login", "auth", "account", "accounts", "my", "beta", "demo", "smtp", "imap", "ftp",
        "ns1", "ns2", "cdn", "static", "assets", "docs", "blog", "dev", "test", "staging", "root",
        # Studio apps, by name and by path
        "mailstudio", "ledgerstudio", "formstudio", "astrologystudio", "markdownstudio",
        "dashboardstudio", "ledger", "forms", "astrology", "markdown", "dashboard",
        # F10: the apps customers sign in to, by path
        "contact", "members", "groups", "bookings", "pages", "campaign", "customer", "customers",
    }
)  # fmt: skip


def problem(username: str) -> str | None:
    """Why `username` can't be used, in plain words; None when it's fine."""
    if not MIN_LENGTH <= len(username) <= MAX_LENGTH:
        return f"Use {MIN_LENGTH} to {MAX_LENGTH} characters."
    if not _PATTERN.match(username):
        return (
            "Use lowercase letters, numbers and single hyphens, starting with a letter "
            "and not ending with a hyphen."
        )
    if username in RESERVED:
        return "That name is reserved. Please choose another."
    return None


def is_valid(username: str) -> bool:
    return problem(username) is None


def suggest(name: str) -> str:
    """A username made from a business name: 'Café Ré & Co.' → 'cafe-re-co'."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")
    slug = re.sub(r"^[^a-z]+", "", slug)[:MAX_LENGTH].rstrip("-")
    return slug
