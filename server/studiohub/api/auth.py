"""Sign-in: first-run setup, login, logout, and who is signed in.

All under /_hub. The web app calls GET /_hub/session first to choose between the
setup, sign-in and dashboard screens.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Request, Response
from pydantic import EmailStr, Field

from .. import (
    accounts,
    apps,
    audit,
    emailbrand,
    imports,
    install,
    jobs,
    links,
    looks,
    messages,
    twostep,
    usernames,
)
from ..config import Settings
from ..db import transaction
from ..deps import Db, Person, SessionCookie, client_ip, signed_in
from ..errors import ProblemError
from ..mailer import Mailer
from ..schemas import Strict, normalise_email
from ..tenancy import account_url, current_account, is_signup_host
from .users import new_recovery_request

router = APIRouter(tags=["Sign-in"])
Password = Annotated[str, Field(min_length=1, max_length=200)]
Name = Annotated[str, Field(min_length=1, max_length=200)]


class Setup(Strict):
    token: Annotated[str, Field(max_length=100)] = ""
    business_name: Name
    username: Annotated[str, Field(min_length=1, max_length=60)]
    name: Name
    email: EmailStr
    password: Password


class Login(Strict):
    email: EmailStr
    password: Password


def _set_cookie(response: Response, request: Request, token: str) -> None:
    settings: Settings = request.app.state.settings
    # Host-only (no Domain attribute): a session for one account's address is never
    # sent to another account's subdomain.
    response.set_cookie(
        accounts.SESSION_COOKIE,
        token,
        max_age=int(accounts.SESSION_MAX.total_seconds()),
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )


def _session_body(conn: Db, session: accounts.Session) -> dict[str, Any]:
    user = accounts.get_user(conn, session.user_id)
    account = conn.execute("SELECT * FROM accounts WHERE id = ?", (session.account_id,)).fetchone()
    assert user is not None and account is not None
    owner = conn.execute(
        "SELECT u.name, u.email FROM users u JOIN account_roles r ON r.user_id = u.id"
        " WHERE u.account_id = ? AND r.role = 'owner'",
        (session.account_id,),
    ).fetchone()
    return {
        "user": accounts.public_user(user),
        "account": accounts.public_account(account),
        "csrf_token": session.csrf_token,
        "look": looks.get(conn, session.user_id),
        # Who to ask about things only the owner can change ("Ask Sam Lee").
        "owner_name": (owner["name"] or owner["email"]) if owner else None,
    }


_HOW = {
    "password": "Signed in",
    "setup": "Set up the account and signed in",
    "invite": "Accepted their invite and signed in",
    "reset": "Chose a new password and signed in",
    "authenticator": "Signed in with a code from their authenticator app",
    "recovery": "Signed in with a recovery code",
    "passkey": "Signed in with a passkey",
    "set_up": "Set up two-step sign-in and signed in",
}


def _start(
    conn: Db, request: Request, response: Response, user_id: str, account_id: str, how: str = "password"
) -> dict[str, Any]:
    user_agent = request.headers.get("user-agent", "")
    with transaction(conn):
        token = accounts.start_session(
            conn, user_id, account_id, ip=client_ip(request), user_agent=user_agent
        )
        user = accounts.get_user(conn, user_id)
        assert user is not None
        audit.record(
            conn,
            account_id=account_id,
            actor=audit.Actor.someone(user_id, user["name"] or user["email"]),
            kind="sign-in",
            action=f"signed_in.{how}",
            summary=_HOW[how],
            target_type="user",
            target_id=user_id,
            details={"device": accounts.describe_device(user_agent)},
            request=request,
        )
        new_device = accounts.device_is_new(conn, user_id, user_agent)
    if new_device and _wants_new_device_email(user):
        _send_new_device_email(request, conn, user, user_agent)
    _set_cookie(response, request, token)
    session = accounts.load_session(conn, token)
    assert session is not None
    return _session_body(conn, session)


def _wants_new_device_email(user: Any) -> bool:
    """On by default for owners and admins, off for everyone else, unless they've chosen."""
    chosen = user["new_device_email"]
    return bool(chosen) if chosen is not None else user["role"] in ("owner", "admin")


def _send_new_device_email(request: Request, conn: Db, user: Any, user_agent: str) -> None:
    settings: Settings = request.app.state.settings
    account = conn.execute("SELECT * FROM accounts WHERE id = ?", (user["account_id"],)).fetchone()
    mailer: Mailer = request.app.state.mailer
    mailer.send(
        emailbrand.branded(
            conn,
            account["id"],
            messages.new_device(
                to=user["email"],
                name=user["name"],
                account=account["display_name"],
                device=accounts.describe_device(user_agent),
                ip=client_ip(request),
                when=links.now()[:16].replace("T", " "),
                address=account_url(settings, account),
            ),
            account["display_name"],
        )
    )


@router.get("/session", summary="Is setup needed, and who is signed in?")
def session(conn: Db, request: Request, studio_session: SessionCookie = None) -> dict[str, Any]:
    """Public. Never fails because of the session: an ended one just reads as signed out."""
    settings: Settings = request.app.state.settings
    account = current_account(conn, request)
    person = signed_in(request, conn, studio_session, None) if account else None
    body: dict[str, Any] = {
        "mode": "hosted" if settings.hosted else "self-hosted",
        "signup": is_signup_host(settings, request),
        "setup_required": account is None and not settings.hosted,
        "account": accounts.public_account(account) if account else None,
        "user": None,
        "csrf_token": None,
    }
    if person is not None:
        body.update(_session_body(conn, person))
    return body


@router.post("/setup", summary="Create the account and its owner")
def setup(body: Setup, request: Request, response: Response, conn: Db) -> dict[str, Any]:
    """Only works while the install has no account at all (self-hosted first run)."""
    if request.app.state.settings.hosted:
        raise ProblemError(404, "not-found", "Not found", "Hosted accounts start at the signup page.")
    email = normalise_email(body.email)
    username = body.username.lower()
    problem = usernames.problem(username)
    if problem:
        raise ProblemError(422, "bad-username", "Choose another web address name", problem)
    problem = accounts.password_problem(body.password, email)
    if problem:
        raise ProblemError(422, "weak-password", "Choose a stronger password", problem)
    with transaction(conn):
        if accounts.account_count(conn):
            raise ProblemError(
                409, "already-set-up", "Already set up", "This install already has an account."
            )
        if not install.setup_token_ok(conn, body.token):
            raise ProblemError(403, "bad-setup-token", "That setup code isn't right", None)
        install.setup_done(request.app.state.settings, conn)
        account_id = accounts.create_account(
            conn, username=username, display_name=body.business_name, plan="self-hosted"
        )
        user_id = accounts.create_user(
            conn, account_id=account_id, email=email, name=body.name, role="owner", password=body.password
        )
    return _start(conn, request, response, user_id, account_id, how="setup")


class Signup(Strict):
    business_name: Name
    username: Annotated[str, Field(min_length=1, max_length=60)]
    name: Name
    email: EmailStr
    website: Annotated[str, Field(max_length=200)] = ""
    """A field people never see. Bots fill it in; anyone who does is quietly ignored."""


@router.post("/signup", status_code=202, summary="Start a hosted account")
def signup(body: Signup, request: Request, conn: Db) -> dict[str, Any]:
    """Hosted only, on the bare domain. Creates the account and emails its owner a link to
    their new address, where they choose a password: that's also how the email is verified."""
    settings: Settings = request.app.state.settings
    if not settings.hosted or not is_signup_host(settings, request):
        raise ProblemError(404, "not-found", "Not found", None)
    email = normalise_email(body.email)
    username = body.username.lower()
    problem = usernames.problem(username)
    if problem:
        raise ProblemError(422, "bad-username", "Choose another web address", problem)
    sent = {"status": "check-your-email", "email": email}
    if body.website:
        return sent  # a bot: look the same, do nothing
    throttle: accounts.LoginThrottle = request.app.state.signup_throttle
    keys = (f"signup:{email}", f"signup-ip:{client_ip(request)}")
    if throttle.blocked(*keys):
        raise ProblemError(429, "too-many-attempts", "Too many signups", "Wait a while and try again.")
    throttle.failed(*keys)
    with transaction(conn):
        if conn.execute("SELECT 1 FROM accounts WHERE username = ?", (username,)).fetchone():
            raise ProblemError(409, "username-taken", "That web address is taken", "Please choose another.")
        account_id = accounts.create_account(
            conn, username=username, display_name=body.business_name, plan="free"
        )
        user_id = accounts.create_user(
            conn, account_id=account_id, email=email, name=body.name, role="owner", password=None
        )
        audit.record(
            conn,
            account_id=account_id,
            actor=audit.Actor.someone(user_id, body.name or email),
            kind="account",
            action="account.signed_up",
            summary=f"Signed up {body.business_name} as {username}",
            target_type="account",
            target_id=account_id,
            request=request,
        )
        query = "SELECT id FROM apps WHERE status = 'installed'"
        wanted = settings.signup_apps.strip()
        rows = conn.execute(query).fetchall() if wanted == "all" else []
        if wanted not in ("all", "none", ""):
            slugs = [s.strip() for s in wanted.split(",") if s.strip()]
            rows = conn.execute(f"{query} AND slug IN ({','.join('?' * len(slugs))})", slugs).fetchall()
        for row in rows:
            app = conn.execute("SELECT * FROM apps WHERE id = ?", (row["id"],)).fetchone()
            apps.enable(conn, account_id, app["id"])
            roles = apps.manifest_of(app).role_ids()
            apps.set_grant(
                conn, user_id, app, "owner" if "owner" in roles else apps.manifest_of(app).default_role
            )
        token = links.create(conn, user_id, "invite")
        account = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    mailer: Mailer = request.app.state.mailer
    mailer.send(
        emailbrand.branded(
            conn,
            account["id"],
            messages.welcome(
                to=email,
                name=body.name,
                account=body.business_name,
                address=account_url(settings, account),
                link=f"{account_url(settings, account)}/invite/{token}",
            ),
            body.business_name,
        )
    )
    return sent


@router.post("/login", summary="Sign in")
def login(body: Login, request: Request, response: Response, conn: Db) -> dict[str, Any]:
    account = current_account(conn, request)
    if account is None:
        raise ProblemError(409, "setup-required", "This install isn't set up yet", None)
    throttle: accounts.LoginThrottle = request.app.state.login_throttle
    email = normalise_email(body.email)
    keys = (f"email:{account['id']}:{email}", f"ip:{client_ip(request)}")
    if throttle.blocked(*keys):
        raise ProblemError(429, "too-many-attempts", "Too many attempts", "Wait 15 minutes and try again.")
    user = accounts.authenticate_password(conn, account["id"], email, body.password)
    if user is None:
        throttle.failed(*keys)
        known = conn.execute(
            "SELECT id, name FROM users WHERE account_id = ? AND email = ?", (account["id"], email)
        ).fetchone()
        with transaction(conn):
            audit.record(
                conn,
                account_id=account["id"],
                actor=audit.Actor.someone(
                    known["id"] if known else None, (known["name"] if known else "") or email
                ),
                kind="sign-in",
                action="sign_in.failed",
                summary=f"Couldn't sign in as {email}: wrong password",
                target_type="user",
                target_id=known["id"] if known else "",
                request=request,
            )
        raise ProblemError(401, "bad-login", "Wrong email or password", None)
    throttle.succeeded(keys[0])
    settings: Settings = request.app.state.settings
    # F9: a second step, or setting one up, before there's a session.
    if twostep.has_factor(conn, user["id"]):
        with transaction(conn):
            token = twostep.start(conn, account["id"], user["id"], "second")
        kinds = {f["kind"] for f in twostep.factors(conn, user["id"])}
        methods = [m for m, k in (("authenticator", "totp"), ("passkey", "passkey")) if k in kinds] + [
            "recovery"
        ]
        return {"two_step": {"token": token, "methods": methods}}
    if twostep.required(settings, conn, user):
        with transaction(conn):
            token = twostep.start(conn, account["id"], user["id"], "set_up")
        return {"set_up_two_step": {"token": token}}
    return _start(conn, request, response, user["id"], account["id"])


@router.post("/logout", status_code=204, summary="Sign out")
def logout(
    request: Request, response: Response, conn: Db, person: Person, studio_session: SessionCookie = None
) -> None:
    if studio_session:
        with transaction(conn):
            accounts.end_session(conn, studio_session)
            audit.record(
                conn,
                account_id=person.account_id,
                actor=audit.actor_for(request, person),
                kind="sign-in",
                action="signed_out",
                summary="Signed out",
                target_type="user",
                target_id=person.user_id,
                request=request,
            )
    response.delete_cookie(accounts.SESSION_COOKIE, path="/")


@router.get("/me/apps", summary="Apps the signed-in person can open")
def my_apps(conn: Db, person: Person) -> dict[str, Any]:
    granted = apps.grants_for_user(conn, person.user_id)
    data = []
    for row in apps.account_apps(conn, person.account_id):
        if row["slug"] in granted:
            app = apps.public_app(row)
            role_names = {r["id"]: r["name"] for r in app["roles"]}
            role = granted[row["slug"]]
            data.append(
                {
                    "slug": app["slug"],
                    "name": app["name"],
                    "path": app["path"],
                    "icon": app["icon"],
                    "role": role_names.get(role, role),
                }
            )
    return {"data": data}


class Profile(Strict):
    name: Annotated[str, Field(max_length=200)]
    email: EmailStr | None = None
    """Owners only, with their password. Owners change everyone else's on People."""
    current_password: Password | None = None


class PasswordChange(Strict):
    current_password: Password
    new_password: Password


@router.patch("/me", summary="Change your name, and an owner's email")
def update_me(body: Profile, request: Request, conn: Db, person: Person) -> dict[str, Any]:
    from .users import change_email, tell_old_address

    before = accounts.get_user(conn, person.user_id)
    assert before is not None
    moving = body.email is not None and normalise_email(body.email) != before["email"]
    if moving:
        if person.role != "owner":
            raise ProblemError(403, "forbidden", "Ask the owner to change your email", None)
        if not accounts.check_password(body.current_password or "", before["password_hash"]):
            raise ProblemError(422, "bad-password", "Enter your password to change your email", None)
    with transaction(conn):
        if moving:
            address = change_email(conn, before, str(body.email))
            audit.record(
                conn,
                account_id=person.account_id,
                actor=audit.actor_for(request, person),
                kind="security",
                action="user.email_changed",
                summary=f"Changed their email to {address}",
                target_type="user",
                target_id=person.user_id,
                details={"before": before["email"]},
                request=request,
            )
        conn.execute("UPDATE users SET name = ? WHERE id = ?", (body.name, person.user_id))
        if body.name != person.name:
            audit.record(
                conn,
                account_id=person.account_id,
                actor=audit.actor_for(request, person),
                kind="people",
                action="user.renamed",
                summary=f"Changed their name to {body.name or person.email}",
                target_type="user",
                target_id=person.user_id,
                details={"before": person.name},
                request=request,
            )
        jobs.user_changed(conn, person.user_id, person.account_id)
    user = accounts.get_user(conn, person.user_id)
    assert user is not None
    if moving:
        tell_old_address(request, conn, user, before["email"])
    return accounts.public_user(user)


@router.post("/me/password", status_code=204, summary="Change your password")
def change_password(
    body: PasswordChange, request: Request, conn: Db, person: Person, studio_session: SessionCookie = None
) -> None:
    """Also signs out every other session of yours."""
    row = conn.execute(
        "SELECT email, password_hash, demo FROM users WHERE id = ?", (person.user_id,)
    ).fetchone()
    if row["demo"]:
        raise ProblemError(
            403, "demo-person", "Demo logins keep their password", "Everyone uses the same one."
        )
    if not accounts.check_password(body.current_password, row["password_hash"]):
        raise ProblemError(422, "bad-password", "Current password is wrong", None)
    problem = accounts.password_problem(body.new_password, row["email"])
    if problem:
        raise ProblemError(422, "weak-password", "Choose a stronger password", problem)
    with transaction(conn):
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (accounts.hash_password(body.new_password), person.user_id),
        )
        accounts.end_other_sessions(conn, person.user_id, studio_session)
        audit.record(
            conn,
            account_id=person.account_id,
            actor=audit.actor_for(request, person),
            kind="security",
            action="password.changed",
            summary="Changed their password, signing out their other devices",
            target_type="user",
            target_id=person.user_id,
            request=request,
        )


@router.post("/me/sign-out-everywhere", status_code=204, summary="Sign out on every device")
def sign_out_everywhere(request: Request, response: Response, conn: Db, person: Person) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (person.user_id,))
        audit.record(
            conn,
            account_id=person.account_id,
            actor=audit.actor_for(request, person),
            kind="security",
            action="signed_out.everywhere",
            summary="Signed out on every device",
            target_type="user",
            target_id=person.user_id,
            request=request,
        )
        jobs.sessions_ended(conn, person.user_id, person.account_id)
    response.delete_cookie(accounts.SESSION_COOKIE, path="/")


# ---------------------------------------------------------------------------
# Getting back in: emailed resets, assisted recovery, and the links themselves


class EmailOnly(Strict):
    email: EmailStr


class LinkAccept(Strict):
    password: Password
    name: Annotated[str | None, Field(max_length=200)] = None


def _throttled(request: Request, kind: str, email: str) -> bool:
    throttle: accounts.LoginThrottle = request.app.state.reset_throttle
    keys = (f"{kind}:{email}", f"{kind}-ip:{client_ip(request)}")
    if throttle.blocked(*keys):
        return True
    throttle.failed(*keys)  # every request counts, successful or not
    return False


@router.post("/password/forgot", status_code=204, summary="Email a password reset link")
def forgot_password(body: EmailOnly, request: Request, conn: Db) -> None:
    """Always answers the same way, so it can't be used to find out who has an account."""
    account = current_account(conn, request)
    email = normalise_email(body.email)
    if account is None or _throttled(request, "reset", email):
        return
    user = conn.execute(
        "SELECT * FROM users WHERE account_id = ? AND email = ? AND status = 'active'", (account["id"], email)
    ).fetchone()
    if user is None:
        return
    with transaction(conn):
        token = links.create(conn, user["id"], "reset")
    settings: Settings = request.app.state.settings
    mailer: Mailer = request.app.state.mailer
    mailer.send(
        emailbrand.branded(
            conn,
            account["id"],
            messages.reset(
                to=email,
                name=user["name"],
                account=account["display_name"],
                link=f"{account_url(settings, account)}/reset/{token}",
            ),
            account["display_name"],
        )
    )


@router.post("/recovery", status_code=204, summary="Ask an admin for help getting back in")
def request_recovery(body: EmailOnly, request: Request, conn: Db) -> None:
    """For someone who has lost access to their email. Always answers the same way."""
    account = current_account(conn, request)
    email = normalise_email(body.email)
    if account is None or _throttled(request, "recovery", email):
        return
    user = conn.execute(
        "SELECT id, name FROM users WHERE account_id = ? AND email = ? AND status = 'active'",
        (account["id"], email),
    ).fetchone()
    if user is not None:
        with transaction(conn):
            new_recovery_request(conn, user["id"])
            audit.record(
                conn,
                account_id=account["id"],
                actor=audit.Actor.someone(user["id"], user["name"] or email),
                kind="security",
                action="recovery.requested",
                summary="Asked an admin for help signing in (can't get into their email)",
                target_type="user",
                target_id=user["id"],
                request=request,
            )


def _link_unusable(row: Any, account: Any) -> bool:
    return (
        row is None or row["status"] == "suspended" or account is None or row["account_id"] != account["id"]
    )


@router.get("/links/{token}", summary="What an invite or reset link is for")
def read_link(token: str, request: Request, conn: Db) -> dict[str, Any]:
    row = links.find(conn, token)
    account = current_account(conn, request)
    if row is None or row["status"] == "suspended" or account is None or row["account_id"] != account["id"]:
        raise ProblemError(410, "link-expired", "This link has expired or been used", None)
    return {
        "purpose": row["purpose"],
        "email": row["email"],
        "name": row["name"],
        "account": row["account_name"],
    }


@router.post("/links/{token}", summary="Choose a password from an invite or reset link")
def accept_link(
    token: str, body: LinkAccept, request: Request, response: Response, conn: Db
) -> dict[str, Any]:
    """Sets the password, ends any other sessions, and signs in."""
    with transaction(conn):
        row = links.find(conn, token)
        account = current_account(conn, request)
        if (
            row is None
            or row["status"] == "suspended"
            or account is None
            or row["account_id"] != account["id"]
        ):
            raise ProblemError(410, "link-expired", "This link has expired or been used", None)
        assert row is not None
        problem = accounts.password_problem(body.password, row["email"])
        if problem:
            raise ProblemError(422, "weak-password", "Choose a stronger password", problem)
        links.use(conn, token)
        conn.execute(
            "UPDATE users SET password_hash = ?, status = 'active', name = COALESCE(?, name) WHERE id = ?",
            (accounts.hash_password(body.password), body.name or None, row["user_id"]),
        )
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (row["user_id"],))
        conn.execute(
            "UPDATE recovery_requests SET status = 'declined' WHERE user_id = ? AND status = 'pending'",
            (row["user_id"],),
        )
        imports.password_chosen(conn, row["user_id"], row["account_id"])  # old app logins can go
        if row["purpose"] == "invite":
            jobs.user_changed(conn, row["user_id"], row["account_id"])  # they can now open their apps
        else:
            jobs.sessions_ended(conn, row["user_id"], row["account_id"])
    how = "invite" if row["purpose"] == "invite" else "reset"
    return _start(conn, request, response, row["user_id"], row["account_id"], how=how)
