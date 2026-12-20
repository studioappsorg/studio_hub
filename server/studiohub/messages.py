"""The words of the hub's emails. Written as plain text; emailbrand.py adds the same words in the
business's look, with a line that's just a link as a button labelled `button`."""

from __future__ import annotations

from .mailer import Email


def invite(*, to: str, name: str, inviter: str, account: str, link: str) -> Email:
    greeting = f"Hi {name}," if name else "Hi,"
    return Email(
        to=to,
        button="Choose a password",
        subject=f"{inviter} invited you to {account}",
        text=f"""{greeting}

{inviter} has invited you to use Studio Apps at {account}.

Choose a password to get started:

{link}

This link works once and lasts 7 days. If you weren't expecting it, you can ignore this email.
""",
    )


def reset(*, to: str, name: str, account: str, link: str) -> Email:
    greeting = f"Hi {name}," if name else "Hi,"
    return Email(
        to=to,
        button="Choose a new password",
        subject=f"Reset your password for {account}",
        text=f"""{greeting}

Someone asked to reset your Studio Apps password at {account}. If it was you, choose a new one here:

{link}

This link works once and lasts 2 hours. If you didn't ask, ignore this email: your password stays the same.
""",
    )


def welcome(*, to: str, name: str, account: str, address: str, link: str) -> Email:
    greeting = f"Hi {name}," if name else "Hi,"
    return Email(
        to=to,
        button="Finish setting up",
        subject=f"Finish setting up {account} on Studio Apps",
        text=f"""{greeting}

Your Studio Apps account for {account} is ready at:

{address}

Choose a password to finish setting it up (this also confirms your email address):

{link}

This link works once and lasts 7 days. If you didn't sign up, ignore this email and nothing more happens.
""",
    )


def moved(*, to: str, name: str, app: str, account: str, link: str) -> Email:
    greeting = f"Hi {name}," if name else "Hi,"
    return Email(
        to=to,
        button="Choose your password",
        subject=f"{app} now signs in with Studio Apps",
        text=f"""{greeting}

{app} at {account} now uses Studio Apps for signing in: one email and password for every
Studio app your team uses. Your work in {app} is all still there.

Choose your Studio Apps password here:

{link}

This link works once and lasts 7 days. Your old {app} password stops working once you've chosen
the new one.
""",
    )


def imported(*, to: str, name: str, app: str, account: str, people: list[str], address: str) -> Email:
    greeting = f"Hi {name}," if name else "Hi,"
    listing = "\n".join(f"  - {p}" for p in people)
    return Email(
        to=to,
        button="Open People",
        subject=f"{len(people)} {app} login{'s' if len(people) != 1 else ''} moved to Studio Apps",
        text=f"""{greeting}

These people had their own {app} logins at {account}. They now sign in with Studio Apps:

{listing}

Each has been emailed a link to choose a Studio Apps password. Until they do, they can't sign in.
You can see who's still to do it, and send their link again, under People:

{address}/people
""",
    )


def new_device(*, to: str, name: str, account: str, device: str, ip: str, when: str, address: str) -> Email:
    greeting = f"Hi {name}," if name else "Hi,"
    where = f" from {ip}" if ip else ""
    return Email(
        to=to,
        button="Open Your details",
        subject=f"New sign-in to {account}",
        text=f"""{greeting}

Someone just signed in to {account} as you, on {device}{where}, at {when} (UTC).

If that was you, there's nothing to do.

If it wasn't, change your password and sign out everywhere, from Your details:

{address}/me

You can turn these emails off on the same page.
""",
    )


def email_changed(*, to: str, name: str, account: str, new: str) -> Email:
    hello = f"Hi {name}," if name else "Hi,"
    return Email(
        to=to,
        subject=f"Your sign-in email for {account} has changed",
        text=f"""{hello}

You now sign in to {account} with {new} instead of this address.

If you weren't expecting this, tell the account's owner straight away.
""",
    )


def customer_link(*, to: str, account: str, link: str) -> Email:
    """A customer's sign-in link (F10): also how they join, and how they get back in."""
    return Email(
        to=to,
        button="Sign in",
        subject=f"Sign in to {account}",
        text=f"""Hi,

Here's your link to sign in to {account}:

{link}

It works once, for 30 minutes. If you didn't ask for it, you can ignore this email.
""",
    )
