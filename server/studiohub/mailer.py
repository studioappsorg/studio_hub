"""Sending the hub's own emails: invites and password resets.

With a mail server configured (STUDIOHUB_SMTP_*), they go out by SMTP; point it at the
Studio Apps relay or any provider. Without one, each email is written to `_hub/outbox/`
as an .eml file and logged, which is what a developer wants locally.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import make_msgid
from typing import Any, Protocol

from .config import Settings
from .db import now

log = logging.getLogger("studiohub")


@dataclass(frozen=True, slots=True)
class Email:
    to: str
    subject: str
    text: str
    html: str | None = None
    button: str = "Open"
    """The label for a line that's just a link, shown as a button in the HTML."""
    """The same words in the business's look (emailbrand.py)."""
    pictures: tuple[Any, ...] = ()
    """The logos the HTML shows as cid:… (emailbrand.Picture), carried in the email."""


class Mailer(Protocol):
    def send(self, email: Email) -> None: ...


def _message(settings: Settings, email: Email) -> EmailMessage:
    message = EmailMessage()
    message["From"] = settings.mail_from
    message["To"] = email.to
    message["Subject"] = email.subject
    message["Message-ID"] = make_msgid(domain="studiohub")
    message.set_content(email.text)
    if email.html:
        message.add_alternative(email.html, subtype="html")
        page = message.get_body(preferencelist=("html",))
        for picture in email.pictures:
            main, _, sub = picture.content_type.partition("/")
            if page is not None:
                page.add_related(
                    picture.content, maintype=main, subtype=sub, cid=f"<{picture.cid}>", disposition="inline"
                )
    return message


class SmtpMailer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def send(self, email: Email) -> None:
        s = self.settings
        context = ssl.create_default_context()
        if s.smtp_security == "tls":
            server: smtplib.SMTP = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=context, timeout=20)
        else:
            server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20)
        with server:
            if s.smtp_security == "starttls":
                server.starttls(context=context)
            if s.smtp_username:
                server.login(s.smtp_username, s.smtp_password)
            server.send_message(_message(s, email))


class OutboxMailer:
    """Writes each email to `_hub/outbox/` instead of sending it."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def send(self, email: Email) -> None:
        self.settings.outbox_dir.mkdir(parents=True, exist_ok=True)
        name = now().replace(":", "").replace(".", "") + "-" + email.to.replace("@", "_at_") + ".eml"
        path = self.settings.outbox_dir / name
        path.write_bytes(bytes(_message(self.settings, email)))
        log.info("No mail server set: wrote %r for %s to %s", email.subject, email.to, path)


def configured_mailer(settings: Settings) -> Mailer:
    return SmtpMailer(settings) if settings.smtp_host else OutboxMailer(settings)
