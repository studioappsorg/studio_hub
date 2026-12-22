"""Email the apps hand to the hub (design §5.3): invoices, booking reminders, form notifications.

An app calls `POST /_hub/api/apps/{app}/accounts/{a}/mail` and gets an id back straight away.
The job runner then sends it, retrying with back-off, by the first of these that applies:

1. **Campaign's Notifications**, when the account uses a Campaign that offers the
   `notifications.send` action: Campaign sends it branded, with the account's settings.
2. **The account's own sending setup** (Settings > Email), in the business's look (emailbrand.py).
3. **The server's mail** when the account hasn't set up sending yet, in the same look.

Every message is in one log, `mail_log`, and failures show in Needs attention.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import parseaddr
from typing import Any

from studioapps.mail import Inline, MailError, Message, Sender, SmtpSender, smtp_sender
from studioapps.mail.queue import RETRY_AFTER
from studioapps.settings import Profile, Sending

from . import apps, business, emailbrand
from .config import Settings
from .db import now
from .ids import new_id
from .mailer import Email, Mailer

log = logging.getLogger("studiohub")

NOTIFY_ACTION = "notifications.send"
KEEP = timedelta(days=90)

# Providers whose API key also works as the SMTP username and password.
_PROVIDER_SMTP: dict[str, str] = {"postmark": "smtp.postmarkapp.com"}


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sender_for(sending: Sending, settings: Settings) -> Sender:
    """The way out for an account's sending. Raises MailError when it can't be used."""
    if sending.method == "smtp":
        return smtp_sender(sending)
    if sending.method == "relay":
        if not settings.relay_host:
            raise MailError("The Studio Apps relay isn't available on this server", retry=False)
        return SmtpSender(
            settings.relay_host, 587, "starttls", sending.relay_username, sending.relay_password
        )
    if sending.method == "provider":
        host = _PROVIDER_SMTP.get(sending.provider.name)
        if host is None:
            raise MailError(
                f"Choose Mail server and enter {sending.provider.name or 'the provider'}'s SMTP details",
                retry=False,
            )
        key = sending.provider.api_key
        return SmtpSender(host, 587, "starttls", key, key)
    raise MailError("Sending email isn't set up yet", retry=False)


SenderFactory = Callable[[Sending, Settings], Sender]


def addressed(message: Message, sending: Sending, profile: Profile) -> Message:
    """Fill in who it's from and who replies go to, from the account's settings."""
    if not message.from_email and sending.from_email:
        message.from_email = str(sending.from_email)
        message.from_name = (
            message.from_name or sending.from_name or profile.trading_name or profile.business_name
        )
    if not message.reply_to:
        message.reply_to = str(sending.reply_to or profile.email or "")
    return message


# --------------------------------------------------------------------------- queueing


def queue(conn: sqlite3.Connection, account_id: str, app_id: str | None, message: Message) -> str:
    """Add a message to send. Refuses one that couldn't ever be sent. Call inside a transaction."""
    _, address = parseaddr(message.to)
    if "@" not in address or "\n" in message.to or "\r" in message.to:
        raise MailError("That isn't an email address", retry=False)
    message.to_email()  # a malformed header is refused now, not on every retry
    mail_id = new_id("mail")
    conn.execute(
        "INSERT INTO mail_log (id, account_id, app_id, to_addr, subject, message, next_attempt_at,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            mail_id,
            account_id,
            app_id,
            message.to[:320],
            message.subject[:300],
            json.dumps(message.to_json()),
            now(),
            now(),
        ),
    )
    return mail_id


def notifications_app(conn: sqlite3.Connection, account_id: str) -> sqlite3.Row | None:
    """The account's Campaign, if it takes messages for Notifications."""
    for app in apps.account_apps(conn, account_id):
        if any(a.id == NOTIFY_ACTION for a in apps.manifest_of(app).actions):
            return app
    return None


Call = Callable[..., Any]
"""JobRunner._call: (app, method, path, body, headers=...) -> reply."""


def send_one(
    conn: sqlite3.Connection,
    settings: Settings,
    row: sqlite3.Row,
    *,
    call: Call,
    server_mailer: Mailer,
    factory: SenderFactory = sender_for,
    server_sender: Sender | None = None,
) -> str:
    """Send one logged message by the first way that applies. Returns the way it went."""
    emailbrand.configure(settings.data_dir)
    account = conn.execute("SELECT * FROM accounts WHERE id = ?", (row["account_id"],)).fetchone()
    message = Message.from_json(json.loads(row["message"]))
    sending: Sending = business.section(conn, row["account_id"], "sending")
    profile: Profile = business.section(conn, row["account_id"], "profile")
    message = addressed(message, sending, profile)

    campaign = notifications_app(conn, row["account_id"])
    # A designed email (with its pictures) is sent as it is: Campaign would put it in its own layout.
    if campaign is not None and row["app_id"] != campaign["id"] and not message.designed:
        from_app = conn.execute("SELECT slug, name FROM apps WHERE id = ?", (row["app_id"],)).fetchone()
        call(
            campaign,
            "POST",
            f"/_studio/accounts/{account['username']}/actions/{NOTIFY_ACTION}",
            {"message": message.to_json(), "from_app": dict(from_app) if from_app else None},
            headers={"Idempotency-Key": row["id"]},
        )
        return "notifications"
    # No Campaign to brand it: the hub puts it in the business's look, as with its own email,
    # unless the app made the whole email in that look already (Inbox's Email designs).
    if not message.designed:
        shown, pictures = emailbrand.carried(
            emailbrand.look(conn, row["account_id"], account["display_name"])
        )
        message.html = emailbrand.page(shown, message.text, message.html)
        message.inline = [*message.inline, *(Inline(p.cid, p.content, p.content_type) for p in pictures)]
    if sending.ready:
        factory(sending, settings).send(message)
        return "account"
    # Nothing set up for the account: the server's own mail (design §5.3).
    if settings.smtp_host:
        name, address = parseaddr(settings.mail_from)
        message.from_name, message.from_email = message.from_name or name, address
        factory_server = SmtpSender(
            settings.smtp_host, settings.smtp_port, settings.smtp_security,
            settings.smtp_username, settings.smtp_password,
        )  # fmt: skip
        (server_sender or factory_server).send(message)
        return "server"
    # No mail server at all (a developer's machine): plain text to the outbox.
    text = message.text
    if message.reply_to:
        text += f"\n\n--\nReply to {message.reply_to}"
    pictures = tuple(emailbrand.Picture(p.cid, p.content, p.content_type) for p in message.inline)
    email = Email(to=message.to, subject=message.subject, text=text, html=message.html, pictures=pictures)
    deliver = getattr(server_mailer, "deliver", None)  # SafeMailer reports failures as text
    problem = None
    try:
        if deliver is not None:
            problem = deliver(email)
        else:
            server_mailer.send(email)
    except Exception as exc:
        raise MailError(f"The server's mail couldn't send it: {exc}") from exc
    if problem:
        raise MailError("The server's mail couldn't send it. Check Settings > Email.")
    return "server"


def send_due(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    call: Call,
    server_mailer: Mailer,
    factory: SenderFactory = sender_for,
    moment: datetime | None = None,
    limit: int = 20,
) -> int:
    at = moment or datetime.now(UTC)
    rows = conn.execute(
        "SELECT * FROM mail_log WHERE status = 'waiting' AND next_attempt_at <= ? ORDER BY next_attempt_at"
        " LIMIT ?",
        (_iso(at), limit),
    ).fetchall()
    for row in rows:
        try:
            via = send_one(conn, settings, row, call=call, server_mailer=server_mailer, factory=factory)
        except Exception as exc:
            retry = exc.retry if isinstance(exc, MailError) else True
            attempts = row["attempts"] + 1
            done = not retry or attempts > len(RETRY_AFTER)
            later = at + timedelta(seconds=RETRY_AFTER[min(attempts, len(RETRY_AFTER)) - 1])
            conn.execute(
                "UPDATE mail_log SET status = ?, attempts = ?, last_error = ?, next_attempt_at = ?"
                " WHERE id = ?",
                ("failed" if done else "waiting", attempts, str(exc)[:500], _iso(later), row["id"]),
            )
            if done:
                log.warning("Gave up on email %s to %s: %s", row["id"], row["to_addr"], exc)
            continue
        conn.execute(
            "UPDATE mail_log SET status = 'sent', via = ?, attempts = attempts + 1, sent_at = ?,"
            " last_error = '', message = '{}' WHERE id = ?",
            (via, _iso(at), row["id"]),
        )
    return len(rows)


def trim(conn: sqlite3.Connection, moment: datetime | None = None) -> int:
    cutoff = _iso((moment or datetime.now(UTC)) - KEEP)
    return conn.execute("DELETE FROM mail_log WHERE created_at < ?", (cutoff,)).rowcount


# --------------------------------------------------------------------------- the log


def public(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "app": row["app_name"] if "app_name" in row.keys() else None,  # noqa: SIM118 (sqlite3.Row)
        "to": row["to_addr"],
        "subject": row["subject"],
        "status": row["status"],
        "via": row["via"],
        "attempts": row["attempts"],
        "error": row["last_error"],
        "created_at": row["created_at"],
        "sent_at": row["sent_at"],
    }


def entries(
    conn: sqlite3.Connection, account_id: str, status: str | None, limit: int = 100, offset: int = 0
) -> tuple[list[Any], int]:
    """A page of the log, newest first, and how many there are altogether."""
    where, args = "m.account_id = ?", [account_id]
    if status:
        where += " AND m.status = ?"
        args.append(status)
    rows = conn.execute(
        "SELECT m.*, a.name AS app_name FROM mail_log m LEFT JOIN apps a ON a.id = m.app_id"
        f" WHERE {where} ORDER BY m.created_at DESC, m.id DESC LIMIT ? OFFSET ?",
        [*args, limit, offset],
    )
    total = conn.execute(f"SELECT COUNT(*) FROM mail_log m WHERE {where}", args).fetchone()[0]
    return [public(r) for r in rows], int(total)


def failures(conn: sqlite3.Connection, account_id: str) -> int:
    """Failed emails nobody has cleared yet, for Needs attention."""
    row = conn.execute(
        "SELECT COUNT(*) FROM mail_log WHERE account_id = ? AND status = 'failed' AND dismissed_at IS NULL",
        (account_id,),
    ).fetchone()
    return int(row[0])
