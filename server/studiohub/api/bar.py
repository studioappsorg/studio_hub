"""/_hub/bar.js and /_hub/bar.css: the slim bar every Studio app shows at the top; /_hub/search.js
and /_hub/search.css: the search box it opens (and the hub's own screens use)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, Response

router = APIRouter(include_in_schema=False)
_STATIC = Path(__file__).resolve().parents[1] / "static"


@router.get("/bar.js")
def bar_js() -> Response:
    """The person's look first (look.js), so an app is in their colours before the bar appears.
    The bar's styles are in here too: fetched on their own, they'd arrive after the bar did."""
    look, css, bar = (_STATIC.joinpath(n).read_text("utf-8") for n in ("look.js", "bar.css", "bar.js"))
    script = f"{look}\nwindow.StudioBarStyles = {json.dumps(css)};\n{bar}"
    return Response(script, media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@router.get("/look.js")
def look_js() -> FileResponse:
    """Each person's own look, for the hub's own pages. Apps get it inside bar.js."""
    return FileResponse(
        _STATIC / "look.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"}
    )


@router.get("/bar.css")
def bar_css() -> FileResponse:
    return FileResponse(_STATIC / "bar.css", media_type="text/css", headers={"Cache-Control": "no-cache"})


@router.get("/search.js")
def search_js() -> FileResponse:
    """Search everywhere: the box the bar opens inside every app, and the hub's own screens."""
    return FileResponse(
        _STATIC / "search.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"}
    )


@router.get("/search.css")
def search_css() -> FileResponse:
    return FileResponse(_STATIC / "search.css", media_type="text/css", headers={"Cache-Control": "no-cache"})
