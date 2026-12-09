"""Security headers on everything the hub serves, and safe sending of its emails."""

from __future__ import annotations

import logging
import secrets
import threading
from dataclasses import dataclass, field

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .mailer import Email, Mailer

log = logging.getLogger("studiohub")

HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"same-origin"),
    (b"x-frame-options", b"DENY"),
    (b"cross-origin-opener-policy", b"same-origin"),
)


class SecurityHeaders:
    """Adds HEADERS to every response that doesn't set them itself."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def add_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                present = {k.lower() for k, _ in message.get("headers", [])}
                message.setdefault("headers", [])
                message["headers"] = [*message["headers"], *[(k, v) for k, v in HEADERS if k not in present]]
            await send(message)

        await self.app(scope, receive, add_headers)


def page_policy(nonce: str, *, setting_up: bool = False, boxed: bool = False) -> str:
    """The Content Security Policy for the hub's own pages.

    `setting_up`: a self-hosted hub with no account yet. The wizard checks the new HTTPS
    address answers before moving there, so it may connect to any HTTPS address. There is
    nothing to leak before the first account exists.

    `boxed`: a screen the bar shows in a box over an app, so pages at this address may frame it."""
    return "; ".join(
        (
            "default-src 'self'",
            f"script-src 'self' 'nonce-{nonce}'",
            "style-src 'self' 'unsafe-inline'",  # Preact sets style attributes
            "img-src 'self' data:",
            "connect-src 'self' https:" if setting_up else "connect-src 'self'",
            "frame-ancestors 'self'" if boxed else "frame-ancestors 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            "object-src 'none'",
        )
    )


def new_nonce() -> str:
    return secrets.token_urlsafe(16)


@dataclass
class MailStats:
    sent: int = 0
    failed: int = 0
    last_error: str = ""
    last_failed_at: str = ""
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


class SafeMailer:
    """Sends through the real mailer, but never lets a mail server's hiccup break a request:
    a failure is logged, counted for /_hub/status, and reported to the caller as text."""

    def __init__(self, inner: Mailer) -> None:
        self.inner = inner
        self.stats = MailStats()

    def send(self, email: Email) -> None:
        self.deliver(email)

    def deliver(self, email: Email) -> str | None:
        from .db import now

        try:
            self.inner.send(email)
        except Exception as exc:
            with self.stats._lock:
                self.stats.failed += 1
                self.stats.last_error = f"{type(exc).__name__}: {exc}"[:300]
                self.stats.last_failed_at = now()
            log.warning("Couldn't send %r to %s: %s", email.subject, email.to, exc)
            return "The email couldn't be sent. Check the mail server settings, then send it again."
        with self.stats._lock:
            self.stats.sent += 1
        return None
