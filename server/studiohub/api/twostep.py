"""Two-step sign-in and passkeys (iteration F9); the rules are in twostep.py.

- `/_hub/login/...`: finishing a sign-in that needs a second step, setting one up when the
  account requires it, and signing in with a passkey alone. No session until it's done.
- `/_hub/me/two-step/...`: Your account > Security: add or remove an authenticator app or
  passkeys, and new recovery codes.
- `/_hub/account/two-step`: the owner's policy.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Path, Request, Response
from pydantic import Field

from .. import accounts, audit, twostep
from ..config import Settings
from ..db import transaction
from ..deps import Db, Owner, Person, client_ip
from ..errors import ProblemError
from ..schemas import Strict
from ..tenancy import current_account

router = APIRouter(tags=["Two-step sign-in"])

Token = Annotated[str, Field(min_length=10, max_length=100)]
FactorId = Annotated[str, Path(pattern=r"^mfa_[0-9A-Z]{26}$")]


class Step(Strict):
    token: Token


class MaybeStep(Strict):
    token: Token | None = None


class Code(Step):
    code: Annotated[str, Field(min_length=1, max_length=40)]


class PasskeyAnswer(Step):
    answer: dict[str, Any]
    name: Annotated[str, Field(max_length=60)] = ""


class Rename(Strict):
    name: Annotated[str, Field(min_length=1, max_length=60)]


class Policy(Strict):
    policy: Literal["optional", "admins", "everyone"]


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _account(conn: Db, request: Request) -> Any:
    account = current_account(conn, request)
    if account is None:
        raise ProblemError(409, "setup-required", "This install isn't set up yet", None)
    return account


def _problem(exc: twostep.StepProblem, status: int = 422) -> ProblemError:
    return ProblemError(status, "two-step", str(exc), None)


def _step(conn: Db, token: str, *purposes: str) -> Any:
    try:
        return twostep.load(conn, token, *purposes)
    except twostep.StepProblem as exc:
        raise _problem(exc, 401) from exc


def _user(conn: Db, user_id: str) -> Any:
    user = accounts.get_user(conn, user_id)
    if user is None or user["status"] != "active":
        raise ProblemError(401, "two-step", "That sign-in has expired. Start again with your password.", None)
    return user


def _signed_in(
    conn: Db, request: Request, response: Response, step: Any, how: str, codes: list[str] | None = None
) -> dict[str, Any]:
    from .auth import _start

    with transaction(conn):
        twostep.finish(conn, step)
    body = _start(conn, request, response, step["user_id"], step["account_id"], how)
    return {**body, "recovery_codes": codes} if codes else body


def _record(conn: Db, request: Request, account_id: str, user: Any, action: str, summary: str) -> None:
    audit.record(
        conn, account_id=account_id, actor=audit.Actor.someone(user["id"], user["name"] or user["email"]),
        kind="security", action=action, summary=summary, target_type="user", target_id=user["id"],
        request=request,
    )  # fmt: skip


# ------------------------------------------------------------------------------ signing in


@router.post("/login/code", summary="Finish signing in with an authenticator or recovery code")
def login_code(body: Code, request: Request, response: Response, conn: Db) -> dict[str, Any]:
    step = _step(conn, body.token, "second")
    user = _user(conn, step["user_id"])
    with transaction(conn):
        how = twostep.check_code(conn, user["id"], body.code)
        if how is None:
            twostep.failed(conn, step)
            audit.record(
                conn, account_id=step["account_id"],
                actor=audit.Actor.someone(user["id"], user["name"] or user["email"]), kind="sign-in",
                action="sign_in.failed", summary=f"Couldn't sign in as {user['email']}: wrong code",
                target_type="user", target_id=user["id"], request=request,
            )  # fmt: skip
    if how is None:
        raise ProblemError(401, "bad-code", "That code isn't right", None)
    if how == "recovery":
        left = conn.execute(
            "SELECT COUNT(*) FROM recovery_codes WHERE user_id = ? AND used_at IS NULL", (user["id"],)
        ).fetchone()[0]
        body_out = _signed_in(conn, request, response, step, "recovery")
        return {**body_out, "recovery_codes_left": int(left)}
    return _signed_in(conn, request, response, step, "authenticator")


@router.post("/login/passkey/options", summary="Ask the device for a passkey to sign in with")
def login_passkey_options(body: MaybeStep, request: Request, conn: Db) -> dict[str, Any]:
    """With the token from the password step, only that person's passkeys; without, a passkey on
    its own signs in (it's both steps)."""
    account = _account(conn, request)
    with transaction(conn):
        if body.token:
            step = _step(conn, body.token, "second")
            options = twostep.sign_in_options(_settings(request), conn, account, step["user_id"])
            twostep.update(conn, step, challenge=options.challenge)
            token = body.token
        else:
            options = twostep.sign_in_options(_settings(request), conn, account, None)
            token = twostep.start(conn, account["id"], None, "passkey_sign_in", challenge=options.challenge)
    return {"options": json.loads(options.json), "token": token}


@router.post("/login/passkey", summary="Sign in with the passkey the device gave")
def login_passkey(body: PasskeyAnswer, request: Request, response: Response, conn: Db) -> dict[str, Any]:
    account = _account(conn, request)
    throttle = request.app.state.login_throttle
    key = f"ip:{client_ip(request)}"
    if throttle.blocked(key):
        raise ProblemError(429, "too-many-attempts", "Too many attempts", "Wait 15 minutes and try again.")
    step = _step(conn, body.token, "second", "passkey_sign_in")
    if not step["challenge"]:
        raise ProblemError(422, "two-step", "Ask for the passkey first", None)
    try:
        with transaction(conn):
            user_id = twostep.check_passkey(
                _settings(request), conn, account, step["challenge"], body.answer, step["user_id"]
            )
            if step["user_id"] is None:  # a passkey alone: whose it was decides who signs in
                conn.execute(
                    "UPDATE login_steps SET user_id = ? WHERE token_hash = ?", (user_id, step["token_hash"])
                )
    except twostep.StepProblem as exc:
        throttle.failed(key)
        raise _problem(exc, 401) from exc
    _user(conn, user_id)
    step = conn.execute("SELECT * FROM login_steps WHERE token_hash = ?", (step["token_hash"],)).fetchone()
    return _signed_in(conn, request, response, step, "passkey")


# ------------------------------------------------------------------------------ setting up while signing in


@router.post("/login/set-up/authenticator", summary="Start setting up an authenticator app, while signing in")
def setup_authenticator(body: Step, request: Request, conn: Db) -> dict[str, Any]:
    step = _step(conn, body.token, "set_up")
    user = _user(conn, step["user_id"])
    offer = twostep.authenticator_offer(user, step["secret"] or None)
    with transaction(conn):
        twostep.update(conn, step, secret=offer["secret"])
    return offer


@router.post(
    "/login/set-up/authenticator/confirm", summary="Finish setting up the authenticator app, and sign in"
)
def setup_authenticator_confirm(body: Code, request: Request, response: Response, conn: Db) -> dict[str, Any]:
    step = _step(conn, body.token, "set_up")
    user = _user(conn, step["user_id"])
    if not step["secret"]:
        raise ProblemError(422, "two-step", "Start setting up the authenticator app first", None)
    try:
        with transaction(conn):
            codes = twostep.add_authenticator(conn, user["id"], step["secret"], body.code)
            _record(conn, request, step["account_id"], user, "two_step.authenticator_added",
                    "Set up an authenticator app for two-step sign-in")  # fmt: skip
    except twostep.StepProblem as exc:
        with transaction(conn):
            twostep.failed(conn, step)
        raise _problem(exc) from exc
    return _signed_in(conn, request, response, step, "set_up", codes)


@router.post("/login/set-up/passkey/options", summary="Ask the device for a new passkey, while signing in")
def setup_passkey_options(body: Step, request: Request, conn: Db) -> dict[str, Any]:
    step = _step(conn, body.token, "set_up")
    user = _user(conn, step["user_id"])
    account = _account(conn, request)
    options = twostep.passkey_options(_settings(request), conn, account, user)
    with transaction(conn):
        twostep.update(conn, step, challenge=options.challenge)
    return {"options": json.loads(options.json)}


@router.post("/login/set-up/passkey", summary="Keep the new passkey, and sign in")
def setup_passkey(body: PasskeyAnswer, request: Request, response: Response, conn: Db) -> dict[str, Any]:
    step = _step(conn, body.token, "set_up")
    user = _user(conn, step["user_id"])
    account = _account(conn, request)
    try:
        with transaction(conn):
            codes = twostep.add_passkey(
                _settings(request), conn, account, user["id"], step["challenge"], body.answer, body.name
            )
            _record(conn, request, account["id"], user, "two_step.passkey_added", "Added a passkey")
    except twostep.StepProblem as exc:
        raise _problem(exc) from exc
    return _signed_in(conn, request, response, step, "set_up", codes)


# ------------------------------------------------------------------------------ Your account > Security


@router.get("/me/two-step", summary="Your two-step sign-in and passkeys")
def my_status(request: Request, conn: Db, person: Person) -> dict[str, Any]:
    return twostep.status(_settings(request), conn, _user(conn, person.user_id))


@router.post("/me/two-step/authenticator", summary="Start adding an authenticator app")
def add_authenticator(request: Request, conn: Db, person: Person) -> dict[str, Any]:
    user = _user(conn, person.user_id)
    offer = twostep.authenticator_offer(user)
    with transaction(conn):
        token = twostep.start(conn, person.account_id, person.user_id, "add", secret=offer["secret"])
    return {**offer, "token": token}


@router.post(
    "/me/two-step/authenticator/confirm", summary="Keep the authenticator app once its code is right"
)
def confirm_authenticator(body: Code, request: Request, conn: Db, person: Person) -> dict[str, Any]:
    step = _step(conn, body.token, "add")
    if step["user_id"] != person.user_id or not step["secret"]:
        raise ProblemError(401, "two-step", "Start adding the authenticator app again", None)
    user = _user(conn, person.user_id)
    try:
        with transaction(conn):
            codes = twostep.add_authenticator(conn, user["id"], step["secret"], body.code)
            twostep.finish(conn, step)
            audit.note(conn, request, person, "security", "two_step.authenticator_added",
                       "Set up an authenticator app for two-step sign-in", target_type="user",
                       target_id=person.user_id, in_transaction=True)  # fmt: skip
    except twostep.StepProblem as exc:
        with transaction(conn):
            twostep.failed(conn, step)
        raise _problem(exc) from exc
    return {**twostep.status(_settings(request), conn, user), "recovery_codes": codes}


@router.post("/me/two-step/passkeys/options", summary="Ask the device for a new passkey")
def add_passkey_options(request: Request, conn: Db, person: Person) -> dict[str, Any]:
    account = _account(conn, request)
    options = twostep.passkey_options(_settings(request), conn, account, _user(conn, person.user_id))
    with transaction(conn):
        token = twostep.start(conn, person.account_id, person.user_id, "add", challenge=options.challenge)
    return {"options": json.loads(options.json), "token": token}


@router.post("/me/two-step/passkeys", summary="Keep the new passkey")
def add_passkey(body: PasskeyAnswer, request: Request, conn: Db, person: Person) -> dict[str, Any]:
    step = _step(conn, body.token, "add")
    if step["user_id"] != person.user_id or not step["challenge"]:
        raise ProblemError(401, "two-step", "Start adding the passkey again", None)
    account = _account(conn, request)
    try:
        with transaction(conn):
            codes = twostep.add_passkey(
                _settings(request), conn, account, person.user_id, step["challenge"], body.answer, body.name
            )
            twostep.finish(conn, step)
            audit.note(conn, request, person, "security", "two_step.passkey_added", "Added a passkey",
                       target_type="user", target_id=person.user_id, in_transaction=True)  # fmt: skip
    except twostep.StepProblem as exc:
        raise _problem(exc) from exc
    return {**twostep.status(_settings(request), conn, _user(conn, person.user_id)), "recovery_codes": codes}


@router.patch("/me/two-step/factors/{factor_id}", summary="Rename a passkey")
def rename_factor(
    factor_id: FactorId, body: Rename, request: Request, conn: Db, person: Person
) -> dict[str, Any]:
    with transaction(conn):
        changed = conn.execute(
            "UPDATE mfa_factors SET name = ? WHERE id = ? AND user_id = ? AND kind = 'passkey'",
            (body.name.strip(), factor_id, person.user_id),
        ).rowcount
    if not changed:
        raise ProblemError(404, "not-found", "There's no such passkey", None)
    return twostep.status(_settings(request), conn, _user(conn, person.user_id))


@router.delete("/me/two-step/factors/{factor_id}", summary="Remove an authenticator app or a passkey")
def remove_factor(factor_id: FactorId, request: Request, conn: Db, person: Person) -> dict[str, Any]:
    user = _user(conn, person.user_id)
    try:
        with transaction(conn):
            gone = twostep.remove_factor(_settings(request), conn, user, factor_id)
            what = "the authenticator app" if gone["kind"] == "totp" else f"the passkey {gone['name']}"
            audit.note(conn, request, person, "security", "two_step.removed", f"Removed {what}",
                       target_type="user", target_id=person.user_id, in_transaction=True)  # fmt: skip
    except twostep.StepProblem as exc:
        raise _problem(exc) from exc
    return twostep.status(_settings(request), conn, user)


@router.post("/me/two-step/recovery-codes", summary="New recovery codes (the old ones stop working)")
def new_codes(request: Request, conn: Db, person: Person) -> dict[str, Any]:
    if not twostep.has_factor(conn, person.user_id):
        raise ProblemError(422, "two-step", "Add an authenticator app or a passkey first", None)
    with transaction(conn):
        codes = twostep.new_recovery_codes(conn, person.user_id)
        audit.note(conn, request, person, "security", "two_step.recovery_codes", "Made new recovery codes",
                   target_type="user", target_id=person.user_id, in_transaction=True)  # fmt: skip
    return {"recovery_codes": codes}


# ------------------------------------------------------------------------------ the owner's policy


_POLICY_WORDS = {
    "optional": "optional",
    "admins": "required for the owner and admins",
    "everyone": "required for everyone",
}


@router.get("/account/two-step", summary="Who must use two-step sign-in")
def get_policy(conn: Db, owner: Owner) -> dict[str, Any]:
    return {"policy": twostep.policy(conn, owner.account_id)}


@router.put("/account/two-step", summary="Choose who must use two-step sign-in")
def put_policy(body: Policy, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """People it newly covers set it up at their next sign-in."""
    with transaction(conn):
        before = twostep.policy(conn, owner.account_id)
        conn.execute("UPDATE accounts SET mfa_policy = ? WHERE id = ?", (body.policy, owner.account_id))
        if before != body.policy:
            words = f"Made two-step sign-in {_POLICY_WORDS[body.policy]}"
            audit.note(conn, request, owner, "security", "two_step.policy", words, in_transaction=True)
    return {"policy": body.policy}
