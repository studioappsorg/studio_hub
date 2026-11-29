"""/_hub/auth: the check Caddy runs before every request to an app."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from .. import gateway
from ..deps import Db
from ..errors import problem_response

router = APIRouter(tags=["Gateway"])


@router.get("/auth", summary="May this request reach the app?")
def auth(request: Request, conn: Db) -> Response:
    """Called by the gateway's forward_auth with the original request's headers."""
    verdict = gateway.check(request, conn)
    if verdict.status == 200:
        return Response(status_code=200, headers=verdict.headers)
    if verdict.location:
        return Response(status_code=302, headers={"Location": verdict.location, "Cache-Control": "no-store"})
    titles = {401: "Please sign in", 403: "No access", 404: "Not found"}
    return problem_response(
        verdict.status, "gateway", titles.get(verdict.status, "Error"), verdict.reason or None, request
    )
