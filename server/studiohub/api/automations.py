"""/_hub/automations: owners and admins make automations, pause them and look after their runs
(design §6). The engine is automations.py; the screen is web/src/pages/Automations.tsx."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Path, Query, Request, Response
from pydantic import Field

from .. import audit, dashboard, recipes
from .. import automations as engine
from ..config import Settings
from ..db import now, transaction
from ..deps import Admin, Db
from ..errors import ProblemError, not_found
from ..schemas import Strict

router = APIRouter(prefix="/automations", tags=["Automations"])

AutomationId = Annotated[str, Path(pattern=r"^aut_[0-9A-Z]{26}$")]
RecipeId = Annotated[str, Path(pattern=r"^[a-z][a-z_]{1,40}$")]
RunId = Annotated[str, Path(pattern=r"^run_[0-9A-Z]{26}$")]
Position = Annotated[int, Path(ge=1, le=engine.MAX_STEPS)]


def _author(admin: Admin) -> engine.Author:
    return engine.Author(admin.user_id, admin.role)


def _automation(conn: Db, admin: Admin, automation_id: str) -> Any:
    row = conn.execute(
        "SELECT * FROM automations WHERE id = ? AND account_id = ?", (automation_id, admin.account_id)
    ).fetchone()
    if row is None:
        raise not_found("Automation", automation_id)
    return row


def _run(conn: Db, admin: Admin, run_id: str) -> Any:
    row = conn.execute(
        "SELECT * FROM automation_runs WHERE id = ? AND account_id = ?", (run_id, admin.account_id)
    ).fetchone()
    if row is None:
        raise not_found("Run", run_id)
    return row


def _invalid(exc: engine.Invalid) -> ProblemError:
    return ProblemError(
        422,
        "invalid-automation",
        "This automation can't be saved yet",
        exc.problems[0] if len(exc.problems) == 1 else f"{len(exc.problems)} things need fixing.",
        problems=exc.problems,
    )


@router.get("/catalog", summary="Every event and action available, with schemas")
def catalog(conn: Db, admin: Admin) -> dict[str, Any]:
    """From the account's apps' manifests, plus the hub's own actions. `allowed` says whether
    this person's roles let them use each one."""
    return engine.catalog(conn, admin.account_id, _author(admin))


class Paused(Strict):
    paused: bool


@router.get("/settings", summary="Whether all automations are paused")
def get_settings(conn: Db, admin: Admin) -> dict[str, bool]:
    row = conn.execute("SELECT automations_paused FROM accounts WHERE id = ?", (admin.account_id,)).fetchone()
    return {"paused": bool(row["automations_paused"])}


@router.put("/settings", summary="Pause every automation, or switch them back on")
def put_settings(body: Paused, request: Request, conn: Db, admin: Admin) -> dict[str, bool]:
    with transaction(conn):
        conn.execute(
            "UPDATE accounts SET automations_paused = ? WHERE id = ?", (int(body.paused), admin.account_id)
        )
        audit.record(
            conn, account_id=admin.account_id, actor=audit.actor_for(request, admin), kind="automations",
            action="automations.paused" if body.paused else "automations.resumed",
            summary="Paused all automations" if body.paused else "Switched automations back on",
            request=request,
        )  # fmt: skip
    return {"paused": body.paused}


@router.get("", summary="The account's automations")
def list_automations(conn: Db, admin: Admin) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT * FROM automations WHERE account_id = ? ORDER BY name COLLATE NOCASE", (admin.account_id,)
    ).fetchall()
    return {"data": [engine.public(conn, r) for r in rows]}


@router.post("", status_code=201, summary="Make an automation")
def create(body: engine.AutomationIn, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    """Webhook steps' secrets are in `secrets`, by step name, this once only."""
    try:
        with transaction(conn):
            automation_id, secrets = engine.save(conn, admin.account_id, _author(admin), body)
            audit.record(
                conn, account_id=admin.account_id, actor=audit.actor_for(request, admin), kind="automations",
                action="automation.created", summary=f"Made the automation {body.name}",
                target_type="automation", target_id=automation_id, request=request,
            )  # fmt: skip
    except engine.Invalid as exc:
        raise _invalid(exc) from exc
    row = _automation(conn, admin, automation_id)
    return {**engine.public(conn, row), "secrets": secrets}


@router.post("/try", summary="Try an automation with a sample event, without running it")
def try_with_sample(body: engine.AutomationIn, conn: Db, admin: Admin) -> dict[str, Any]:
    """Uses the trigger event's example from the app's manifest. Shows whether the conditions
    hold and each step's input filled in; earlier steps' results stand in as `[field from step]`.
    Nothing is called, sent or saved, and it works on an automation that isn't saved yet."""
    return engine.dry_run(conn, admin.account_id, _author(admin), body)


class RecipeAnswers(Strict):
    answers: dict[str, Annotated[str, Field(max_length=200)]] = Field(default_factory=dict)


class RecipeOn(RecipeAnswers):
    switch_off: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list)
    """Apps' own links to switch off, as `<app>:<link id>` from the preview's `links`."""


def _transport(request: Request) -> dashboard.Transport:
    return getattr(request.app.state, "app_transport", None) or dashboard.quick_http


def _recipe(conn: Db, admin: Admin, recipe_id: str, answers: dict[str, str]) -> tuple[Any, Any]:
    try:
        return recipes.build(conn, admin.account_id, recipe_id, answers)
    except recipes.NotOffered as exc:
        if recipe_id not in recipes.BY_ID:
            raise not_found("recipe", recipe_id) from exc
        raise ProblemError(422, "recipe-not-offered", str(exc)) from exc


@router.get("/recipes", summary="Ready-made automations, and whether each can be used here")
def recipe_list(conn: Db, admin: Admin) -> dict[str, Any]:
    return {"data": recipes.listing(conn, admin.account_id)}


@router.post("/recipes/{recipe_id}/preview", summary="What a recipe would do, without switching it on")
def recipe_preview(
    recipe_id: RecipeId, body: RecipeAnswers, request: Request, conn: Db, admin: Admin
) -> dict[str, Any]:
    """The automation it would make, a dry run with the trigger's example event, and any of the
    apps' own links that already do the same job (the owner can have them switched off)."""
    recipe, automation = _recipe(conn, admin, recipe_id, body.answers)
    settings: Settings = request.app.state.settings
    links = recipes.overlapping_links(
        settings, conn, _transport(request), admin.account_id, recipe, body.answers
    )
    return {
        "automation": automation.model_dump(),
        "try": engine.dry_run(conn, admin.account_id, _author(admin), automation),
        "links": links,
    }


@router.post("/recipes/{recipe_id}", status_code=201, summary="Switch a recipe on")
def recipe_on(
    recipe_id: RecipeId, body: RecipeOn, request: Request, conn: Db, admin: Admin
) -> dict[str, Any]:
    """Makes an ordinary automation, marked with its recipe, which can then be changed like any
    other. Apps' own links that do the same job are told, and switched off if listed."""
    recipe, automation = _recipe(conn, admin, recipe_id, body.answers)
    if (
        not recipe.many
        and conn.execute(
            "SELECT 1 FROM automations WHERE account_id = ? AND recipe = ?", (admin.account_id, recipe.id)
        ).fetchone()
    ):
        raise ProblemError(409, "recipe-on", f"{recipe.name} is already switched on")
    settings: Settings = request.app.state.settings
    transport = _transport(request)
    links = recipes.overlapping_links(settings, conn, transport, admin.account_id, recipe, body.answers)
    try:
        with transaction(conn):
            automation_id, secrets = engine.save(conn, admin.account_id, _author(admin), automation)
            conn.execute("UPDATE automations SET recipe = ? WHERE id = ?", (recipe.id, automation_id))
            audit.record(
                conn, account_id=admin.account_id, actor=audit.actor_for(request, admin), kind="automations",
                action="automation.created", summary=f"Switched on the recipe {recipe.name}",
                target_type="automation", target_id=automation_id, request=request,
            )  # fmt: skip
    except engine.Invalid as exc:
        raise _invalid(exc) from exc
    problems = recipes.tell_links(
        settings, conn, transport, admin.account_id, links, automation.name, set(body.switch_off)
    )
    row = _automation(conn, admin, automation_id)
    return {**engine.public(conn, row), "secrets": secrets, "links": links, "problems": problems}


@router.get("/runs", summary="Runs, newest first")
def runs(
    conn: Db,
    admin: Admin,
    status: Annotated[Literal["queued", "running", "done", "failed", "stopped"] | None, Query()] = None,
    automation: Annotated[str | None, Query(pattern=r"^aut_[0-9A-Z]{26}$")] = None,
    before: Annotated[str | None, Query(pattern=r"^run_[0-9A-Z]{26}$")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    """`status=failed` also lists runs stopped by the loop guard. Page with `before=<last id>`."""
    sql = "SELECT * FROM automation_runs WHERE account_id = ?"
    args: list[Any] = [admin.account_id]
    if status == "failed":
        sql += " AND status IN ('failed', 'stopped')"
    elif status:
        sql += " AND status = ?"
        args.append(status)
    if automation:
        sql += " AND automation_id = ?"
        args.append(automation)
    if before:
        sql += " AND id < ?"
        args.append(before)
    rows = conn.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limit)).fetchall()
    names = {
        r["id"]: r["name"]
        for r in conn.execute("SELECT id, name FROM automations WHERE account_id = ?", (admin.account_id,))
    }
    return {
        "data": [
            {
                **engine.run_public(conn, r, visible=engine.visible_to(conn, r, admin.user_id)),
                "automation": names.get(r["automation_id"]),
            }
            for r in rows
        ],
        "more": len(rows) == limit,
    }


@router.get("/runs/{run_id}", summary="A run, with each step's input, output and error")
def run(run_id: RunId, conn: Db, admin: Admin) -> dict[str, Any]:
    """Inputs, outputs, errors and the event only for someone who can open every app it uses."""
    return _detail(conn, admin, run_id)


def _detail(conn: Db, admin: Admin, run_id: str) -> dict[str, Any]:
    row = _run(conn, admin, run_id)
    return engine.run_public(conn, row, steps=True, visible=engine.visible_to(conn, row, admin.user_id))


def _step_change(
    kind: Literal["retry", "skip"], run_id: str, position: int, request: Request, conn: Db, admin: Admin
) -> dict[str, Any]:
    row = _run(conn, admin, run_id)
    try:
        with transaction(conn):
            (engine.retry_from if kind == "retry" else engine.skip)(conn, run_id, position)
            audit.record(
                conn, account_id=admin.account_id, actor=audit.actor_for(request, admin), kind="automations",
                action=f"automation.run_{kind}",
                summary=f"{'Retried' if kind == 'retry' else 'Skipped'} step {position} of a run",
                target_type="automation", target_id=row["automation_id"], details={"run": run_id},
                request=request,
            )  # fmt: skip
    except engine.NotPossible as exc:
        raise ProblemError(409, "not-possible", str(exc)) from exc
    return _detail(conn, admin, run_id)


@router.post("/runs/{run_id}/steps/{position}/retry", summary="Run again from this step")
def retry(run_id: RunId, position: Position, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    return _step_change("retry", run_id, position, request, conn, admin)


@router.post("/runs/{run_id}/steps/{position}/skip", summary="Skip the step it stopped at and carry on")
def skip(run_id: RunId, position: Position, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    return _step_change("skip", run_id, position, request, conn, admin)


@router.post("/runs/{run_id}/dismiss", status_code=204, summary="Take a stopped run out of Needs attention")
def dismiss(run_id: RunId, conn: Db, admin: Admin) -> Response:
    _run(conn, admin, run_id)
    with transaction(conn):
        conn.execute(
            "UPDATE automation_runs SET dismissed_at = ? WHERE id = ? AND dismissed_at IS NULL",
            (now(), run_id),
        )
    return Response(status_code=204)


@router.get("/{automation_id}", summary="An automation")
def get(automation_id: AutomationId, conn: Db, admin: Admin) -> dict[str, Any]:
    return engine.public(conn, _automation(conn, admin, automation_id))


@router.put("/{automation_id}", summary="Change an automation")
def update(
    automation_id: AutomationId, body: engine.AutomationIn, request: Request, conn: Db, admin: Admin
) -> dict[str, Any]:
    """The person saving becomes its author: from now on it runs within their app roles.
    A webhook step keeps its secret; a new one's is in `secrets`, this once only."""
    _automation(conn, admin, automation_id)
    try:
        with transaction(conn):
            _, secrets = engine.save(conn, admin.account_id, _author(admin), body, automation_id)
            audit.record(
                conn, account_id=admin.account_id, actor=audit.actor_for(request, admin), kind="automations",
                action="automation.changed", summary=f"Changed the automation {body.name}",
                target_type="automation", target_id=automation_id, request=request,
            )  # fmt: skip
    except engine.Invalid as exc:
        raise _invalid(exc) from exc
    return {**engine.public(conn, _automation(conn, admin, automation_id)), "secrets": secrets}


def _set_status(
    automation_id: str, status: Literal["on", "paused"], request: Request, conn: Db, admin: Admin
) -> dict[str, Any]:
    row = _automation(conn, admin, automation_id)
    with transaction(conn):
        conn.execute("UPDATE automations SET status = ? WHERE id = ?", (status, automation_id))
        audit.record(
            conn, account_id=admin.account_id, actor=audit.actor_for(request, admin), kind="automations",
            action=f"automation.{'resumed' if status == 'on' else 'paused'}",
            summary=f"{'Switched on' if status == 'on' else 'Paused'} the automation {row['name']}",
            target_type="automation", target_id=automation_id, request=request,
        )  # fmt: skip
    return engine.public(conn, _automation(conn, admin, automation_id))


@router.post("/{automation_id}/pause", summary="Pause an automation")
def pause(automation_id: AutomationId, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    return _set_status(automation_id, "paused", request, conn, admin)


@router.post("/{automation_id}/resume", summary="Switch an automation back on")
def resume(automation_id: AutomationId, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    """Runs that were waiting at a step carry on."""
    return _set_status(automation_id, "on", request, conn, admin)


@router.delete("/{automation_id}", status_code=204, summary="Delete an automation and its runs")
def delete(automation_id: AutomationId, request: Request, conn: Db, admin: Admin) -> Response:
    row = _automation(conn, admin, automation_id)
    with transaction(conn):
        conn.execute("DELETE FROM automations WHERE id = ?", (automation_id,))
        audit.record(
            conn, account_id=admin.account_id, actor=audit.actor_for(request, admin), kind="automations",
            action="automation.deleted", summary=f"Deleted the automation {row['name']}",
            target_type="automation", target_id=automation_id, request=request,
        )  # fmt: skip
    return Response(status_code=204)
