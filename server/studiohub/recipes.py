"""Recipes: ready-made automations switched on in one go, then ordinary and editable
(StudioHub-Functional-Design.md §6.5, iteration F7).

A recipe is offered only when the apps it needs are installed and declare the events and
actions it uses, so an older app is never handed a step it can't take. Steps for apps that
aren't required (Contact, mostly) are left out when those apps aren't there: until Contact is
installed, recipes match people by email.

Switching one on goes through `automations.save()` like any automation, so the same checks,
permissions and guards apply. The automation keeps the recipe's id in `recipe`.

Some recipes ask the owner a question first (which form, which list). The answer goes in where
the recipe says `{"$ask": "<key>"}`.

**Direct links** (design §6.8). Apps can have their own links that do a recipe's job, such as
Forms adding a form's answers to a Campaign list. An app that has them sets `links: true` in its
manifest and answers, signed like every hub call:

- `GET  /_studio/accounts/{account}/links` → `{"links": [{"id", "name", "recipe", "on",
  "match", "covered_by"}]}`. `match` is the recipe answers the link stands for (`{"form_id": …}`).
- `POST /_studio/accounts/{account}/links/{id}` with `{"on": bool, "covered_by": str | null}`.
  `covered_by` names the hub automation doing the same job, so the app can say so beside its
  link; null clears it.

When a recipe is switched on, the hub tells each matching link it's covered, and switches it off
if the owner agreed.
"""

from __future__ import annotations

import copy
import json
import logging
import sqlite3
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from . import apps, automations, jws
from .config import Settings
from .dashboard import Transport
from .keys import ensure_signing_key

log = logging.getLogger("studiohub.recipes")

CONTACT = "contact"


@dataclass(frozen=True)
class Ask:
    """A question for the owner before switching the recipe on."""

    key: str
    label: str
    hint: str = ""


@dataclass(frozen=True)
class RecipeStep:
    name: str
    app: str
    action: str
    input: dict[str, Any]
    optional: bool = False
    """Left out when its app isn't installed (or doesn't take the action), instead of hiding the recipe."""
    instead_of: str | None = None
    """Used only when the step with this name was left out: a second way to do the same thing."""


@dataclass(frozen=True)
class Recipe:
    id: str
    name: str
    summary: str
    app: str
    event: str
    steps: tuple[RecipeStep, ...]
    conditions: tuple[dict[str, Any], ...] = ()
    asks: tuple[Ask, ...] = ()
    many: bool = False
    """Can be switched on more than once, with different answers (one per form, say)."""
    needs: tuple[str, ...] = field(default=())
    """Apps that must be installed, besides the trigger's."""


def _source(app: str, id_: str, name: str) -> dict[str, str]:
    return {"app": app, "id": id_, "name": name}


_RECEIPT_TEXT = (
    "Hi {{event.customer.name}},\n\n"
    "Thank you. We've received your payment of {{event.total}} {{event.currency}} for invoice"
    " {{event.number}}.\n\nThis email is your receipt."
)

RECIPES: tuple[Recipe, ...] = (
    Recipe(
        id="website_sale",
        name="Website sale",
        summary=(
            "When an invoice for something sold online is paid in Ledger, add the buyer to Contact and"
            " send them a receipt."
        ),
        app="ledger",
        event="invoice.paid",
        # A booking's invoice is "Booking paid", below, so the two never both send a receipt.
        conditions=({"field": "event.source.app", "op": "not_equals", "value": "bookings"},),
        steps=(
            RecipeStep(
                "contact",
                CONTACT,
                "contact.upsert",
                {
                    "email": "{{event.email}}",
                    "name": "{{event.customer.name}}",
                    "source": _source("ledger", "{{event.invoice_id}}", "{{event.number}}"),
                },
                optional=True,
            ),
            RecipeStep(
                "receipt",
                "mail",
                "notification.send",
                {
                    "to": "{{event.email}}",
                    "subject": "Your receipt for {{event.number}}",
                    "text": _RECEIPT_TEXT,
                },
                optional=True,
            ),
            RecipeStep(
                "send_invoice",
                "ledger",
                "invoice.send",
                {"invoice_id": "{{event.invoice_id}}"},
                instead_of="receipt",
            ),
        ),
    ),
    Recipe(
        id="new_booking",
        name="New booking",
        summary="When someone books in Bookings, add them to Contact with a note of the booking.",
        app="bookings",
        event="booking.created",
        needs=(CONTACT,),
        steps=(
            RecipeStep(
                "contact",
                CONTACT,
                "contact.upsert",
                {
                    "email": "{{event.customer.email}}",
                    "name": "{{event.customer.name}}",
                    "phone": "{{event.customer.phone}}",
                    "source": _source("bookings", "{{event.id}}", "{{event.title}}"),
                },
            ),
            RecipeStep(
                "note",
                CONTACT,
                "note.add",
                {
                    "email": "{{event.customer.email}}",
                    "text": "Booked {{event.title}} for {{event.when}}",
                    "source": _source("bookings", "{{event.id}}", "{{event.title}}"),
                },
            ),
        ),
    ),
    Recipe(
        id="booking_paid",
        name="Booking paid",
        summary="When the invoice for a booking is paid in Ledger, send the customer a receipt.",
        app="ledger",
        event="invoice.paid",
        needs=("bookings",),
        conditions=({"field": "event.source.app", "op": "equals", "value": "bookings"},),
        steps=(
            RecipeStep(
                "receipt",
                "mail",
                "notification.send",
                {
                    "to": "{{event.email}}",
                    "subject": "Your receipt for {{event.number}}",
                    "text": _RECEIPT_TEXT,
                },
                optional=True,
            ),
            RecipeStep(
                "send_invoice",
                "ledger",
                "invoice.send",
                {"invoice_id": "{{event.invoice_id}}"},
                instead_of="receipt",
            ),
        ),
    ),
    Recipe(
        id="form_answer_to_contact",
        name="Form answer to contact",
        summary=(
            "When someone answers a form and ticks its consent box, add them to Contact and to a list in"
            " Campaign, and tell you."
        ),
        app="forms",
        event="response.received",
        needs=("mail",),
        many=True,
        asks=(
            Ask("form_id", "Which form", "The form's id, from its address in Forms (frm_…)"),
            Ask("list_id", "Which Campaign list", "The list's id, from its address in Campaign (lst_…)"),
        ),
        conditions=(
            {"field": "event.form_id", "op": "equals", "value": {"$ask": "form_id"}},
            {"field": "event.consent", "op": "equals", "value": True},
        ),
        steps=(
            RecipeStep(
                "contact",
                CONTACT,
                "contact.upsert",
                {
                    "email": "{{event.email}}",
                    "name": "{{event.name}}",
                    "source": _source("forms", "{{event.response_id}}", "{{event.form_name}}"),
                },
                optional=True,
            ),
            RecipeStep(
                "subscribe",
                "mail",
                "list.subscribe",
                {
                    "list_id": {"$ask": "list_id"},
                    "email": "{{event.email}}",
                    "name": "{{event.name}}",
                    "consent_source": "Forms: {{event.form_name}}",
                },
            ),
            RecipeStep(
                "tell",
                automations.HUB,
                "notify",
                {"text": "New answer to {{event.form_name}} from {{event.name}}", "to": ["owners"]},
            ),
        ),
    ),
    Recipe(
        id="unsubscribe_everywhere",
        name="Unsubscribe everywhere",
        summary="When someone asks for no more email in Contact, stop all email to them in Campaign.",
        app=CONTACT,
        event="contact.consent_changed",
        needs=("mail",),
        conditions=({"field": "event.do_not_email", "op": "equals", "value": True},),
        steps=(
            RecipeStep(
                "suppress",
                "mail",
                "contact.suppress",
                {"email": "{{event.person.email}}", "reason": "{{event.what}} (from Contact)"},
            ),
        ),
    ),
    Recipe(
        id="new_member",
        name="New member",
        summary="When someone joins in Members, add them to Contact with a note of what they joined.",
        app="members",
        event="member.joined",
        needs=(CONTACT,),
        steps=(
            RecipeStep(
                "contact",
                CONTACT,
                "contact.upsert",
                {
                    "email": "{{event.person.email}}",
                    "name": "{{event.person.name}}",
                    "source": _source("members", "{{event.product.id}}", "{{event.product.name}}"),
                },
            ),
            RecipeStep(
                "note",
                CONTACT,
                "note.add",
                {
                    "email": "{{event.person.email}}",
                    "text": "Joined {{event.product.name}}",
                    "source": _source("members", "{{event.product.id}}", "{{event.product.name}}"),
                },
            ),
        ),
    ),
    Recipe(
        id="course_completed",
        name="Course completed",
        summary="When someone finishes a course in Members, send them a congratulations email.",
        app="members",
        event="course.completed",
        needs=("mail",),
        steps=(
            RecipeStep(
                "congratulate",
                "mail",
                "notification.send",
                {
                    "to": "{{event.person.email}}",
                    "subject": "Congratulations on finishing {{event.course.title}}",
                    "text": "Well done, {{event.person.name}}! You've finished {{event.course.title}}.\n\n"
                    '{{event.certificate_url | default: ""}}',
                },
            ),
        ),
    ),
)

BY_ID = {r.id: r for r in RECIPES}


class NotOffered(Exception):
    """The recipe can't be used here; the message says why, in words."""


# ------------------------------------------------------------------------------ what's offered


def _has(conn: sqlite3.Connection, account_id: str, app: str, action: str) -> bool:
    if app == automations.HUB:
        return action in automations.BUILT_INS
    return automations.action_of(conn, account_id, app, action) is not None


def _reports(conn: sqlite3.Connection, account_id: str, app: str, event: str) -> bool:
    row = apps.app_by_slug(conn, account_id, app)
    return row is not None and any(e.type == event for e in apps.manifest_of(row).events)


def _app_name(conn: sqlite3.Connection, account_id: str, slug: str) -> str:
    row = apps.app_by_slug(conn, account_id, slug)
    return str(row["name"]) if row is not None else slug


def steps_for(conn: sqlite3.Connection, account_id: str, recipe: Recipe) -> list[RecipeStep]:
    """The recipe's steps that this account's apps can take. Raises NotOffered if a step that
    isn't optional can't be taken."""
    kept: list[RecipeStep] = []
    left_out: set[str] = set()
    for step in recipe.steps:
        if step.instead_of is not None:
            if step.instead_of in left_out and _has(conn, account_id, step.app, step.action):
                kept.append(step)
            continue
        if _has(conn, account_id, step.app, step.action):
            kept.append(step)
        elif step.optional:
            left_out.add(step.name)
        else:
            raise NotOffered(f"{_app_name(conn, account_id, step.app)} can't yet {step.action}")
    if not kept:
        raise NotOffered("None of its steps can be done with the apps here")
    return kept


def missing(conn: sqlite3.Connection, account_id: str, recipe: Recipe) -> list[str]:
    """What's stopping the recipe here, in words; empty when it can be used."""
    wanted = [recipe.app, *recipe.needs]
    absent = [slug for slug in wanted if apps.app_by_slug(conn, account_id, slug) is None]
    if absent:
        return [f"Needs {', '.join(_NAMES.get(s, s) for s in absent)}"]
    if not _reports(conn, account_id, recipe.app, recipe.event):
        return [
            f"{_app_name(conn, account_id, recipe.app)} needs updating: it doesn't report {recipe.event} yet"
        ]
    try:
        steps_for(conn, account_id, recipe)
    except NotOffered as exc:
        return [f"{exc}: update it under Apps"]
    return []


_NAMES = {
    "mail": "Campaign", "ledger": "Ledger", "forms": "Forms", "bookings": "Bookings", "contact": "Contact",
    "members": "Members", "pages": "Pages", "groups": "Groups",
}  # fmt: skip


def listing(conn: sqlite3.Connection, account_id: str) -> list[dict[str, Any]]:
    """Every recipe, with whether it can be used here and the automations already made from it."""
    made: dict[str, list[dict[str, str]]] = {}
    for row in conn.execute(
        "SELECT id, name, status, recipe FROM automations WHERE account_id = ? AND recipe != ''"
        " ORDER BY created_at",
        (account_id,),
    ):
        made.setdefault(row["recipe"], []).append(
            {"id": row["id"], "name": row["name"], "status": row["status"]}
        )
    out = []
    for recipe in RECIPES:
        blocked = missing(conn, account_id, recipe)
        apps_used: list[str] = []
        if not blocked:
            for slug in [recipe.app, *(s.app for s in steps_for(conn, account_id, recipe))]:
                if slug not in apps_used:
                    apps_used.append(slug)
        out.append(
            {
                "id": recipe.id,
                "name": recipe.name,
                "summary": recipe.summary,
                "apps": apps_used or [recipe.app, *recipe.needs],
                "available": not blocked,
                "why_not": blocked[0] if blocked else None,
                "asks": [{"key": a.key, "label": a.label, "hint": a.hint} for a in recipe.asks],
                "many": recipe.many,
                "automations": made.get(recipe.id, []),
            }
        )
    return out


# ------------------------------------------------------------------------------ building one


def _fill(value: Any, answers: dict[str, str]) -> Any:
    if isinstance(value, dict):
        if set(value) == {"$ask"}:
            return answers[value["$ask"]]
        return {k: _fill(v, answers) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, answers) for v in value]
    return value


def build(
    conn: sqlite3.Connection, account_id: str, recipe_id: str, answers: dict[str, str]
) -> tuple[Recipe, automations.AutomationIn]:
    """The automation the recipe makes here, with the owner's answers filled in."""
    recipe = BY_ID.get(recipe_id)
    if recipe is None:
        raise NotOffered("There's no such recipe")
    blocked = missing(conn, account_id, recipe)
    if blocked:
        raise NotOffered(blocked[0])
    given = {a.key: str(answers.get(a.key, "")).strip() for a in recipe.asks}
    unanswered = [a.label for a in recipe.asks if not given[a.key]]
    if unanswered:
        raise NotOffered(f"Answer first: {', '.join(unanswered)}")
    steps = steps_for(conn, account_id, recipe)
    name = recipe.name
    if recipe.asks:
        name = f"{recipe.name} ({', '.join(given[a.key] for a in recipe.asks)})"[:100]
    body = automations.AutomationIn.model_validate(
        {
            "name": name,
            "trigger": {
                "app": recipe.app,
                "event": recipe.event,
                "conditions": [_fill(copy.deepcopy(c), given) for c in recipe.conditions],
            },
            "steps": [
                {
                    "name": s.name,
                    "app": s.app,
                    "action": s.action,
                    "input": _fill(copy.deepcopy(s.input), given),
                }
                for s in steps
            ],
            "status": "on",
        }
    )
    return recipe, body


# ------------------------------------------------------------------------------ apps' own links


def _signed(settings: Settings, conn: sqlite3.Connection, app: sqlite3.Row) -> dict[str, str]:
    install = conn.execute("SELECT install_id FROM install").fetchone()["install_id"]
    token = jws.sign(ensure_signing_key(settings), {"iss": install, "aud": app["slug"], "sub": "studiohub"})
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def _account_name(conn: sqlite3.Connection, account_id: str) -> str:
    return str(
        conn.execute("SELECT username FROM accounts WHERE id = ?", (account_id,)).fetchone()["username"]
    )


def overlapping_links(
    settings: Settings,
    conn: sqlite3.Connection,
    transport: Transport,
    account_id: str,
    recipe: Recipe,
    answers: dict[str, str],
) -> list[dict[str, Any]]:
    """Apps' own links that do this recipe's job (with these answers), and are switched on.
    An app that can't be reached is skipped: its link stays as it is."""
    found: list[dict[str, Any]] = []
    account = _account_name(conn, account_id)
    for row in apps.account_apps(conn, account_id):
        if not apps.manifest_of(row).links:
            continue
        url = f"{row['upstream'].rstrip('/')}/_studio/accounts/{quote(account)}/links"
        try:
            status, reply = transport("GET", url, _signed(settings, conn, row), None)
            listed = json.loads(reply).get("links", []) if 200 <= status < 300 else []
        except (OSError, ValueError, AttributeError) as exc:
            log.info("couldn't ask %s for its links: %s", row["slug"], exc)
            continue
        for link in listed if isinstance(listed, list) else []:
            if not isinstance(link, dict) or link.get("recipe") != recipe.id or not link.get("on"):
                continue
            match = link.get("match") or {}
            if isinstance(match, dict) and all(str(answers.get(k, "")) == str(v) for k, v in match.items()):
                found.append(
                    {
                        "app": row["slug"],
                        "app_name": row["name"],
                        "id": str(link.get("id")),
                        "name": link.get("name"),
                    }
                )
    return found


def tell_links(
    settings: Settings,
    conn: sqlite3.Connection,
    transport: Transport,
    account_id: str,
    links: list[dict[str, Any]],
    automation_name: str,
    switch_off: set[str],
) -> list[str]:
    """Tell each link a hub automation does its job, switching off those the owner chose.
    Returns, in words, any that couldn't be told (the automation is made all the same)."""
    problems = []
    account = _account_name(conn, account_id)
    for link in links:
        row = apps.app_by_slug(conn, account_id, link["app"])
        if row is None:
            continue
        key = f"{link['app']}:{link['id']}"
        body = {"on": key not in switch_off, "covered_by": automation_name}
        where = f"/_studio/accounts/{quote(account)}/links/{quote(link['id'], safe='')}"
        url = row["upstream"].rstrip("/") + where
        try:
            status, _ = transport("POST", url, _signed(settings, conn, row), json.dumps(body).encode())
        except OSError:
            status = 0
        if not 200 <= status < 300:
            problems.append(
                f"{link['app_name']} couldn't be told about its link “{link['name']}”."
                " Switch it off there if you don't want both."
            )
    return problems
