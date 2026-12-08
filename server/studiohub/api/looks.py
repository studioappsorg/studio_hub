"""/_hub/me/look: how the signed-in person likes StudioHub and their apps to look."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter

from .. import looks
from ..deps import Db, Person
from ..schemas import Strict

router = APIRouter(prefix="/me/look", tags=["Appearance"])


class Mode(Strict):
    mode: Literal["light", "dark"]


@router.get("", summary="Your look (null: the standard one)")
def get_look(conn: Db, person: Person) -> dict[str, Any]:
    return {"look": looks.get(conn, person.user_id)}


@router.put("", summary="Change your look")
def put_look(body: looks.Look, conn: Db, person: Person) -> dict[str, Any]:
    looks.save(conn, person.user_id, body)
    return {"look": looks.get(conn, person.user_id)}


@router.patch("", summary="Switch between light and dark")
def patch_look(body: Mode, conn: Db, person: Person) -> dict[str, Any]:
    looks.save_mode(conn, person.user_id, body.mode)
    return {"look": looks.get(conn, person.user_id)}


@router.delete("", status_code=204, summary="Go back to the standard look")
def delete_look(conn: Db, person: Person) -> None:
    looks.clear(conn, person.user_id)
