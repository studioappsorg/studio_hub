"""/_hub/bar.js and /_hub/bar.css: the slim bar every Studio app shows at the top; /_hub/search.js
and /_hub/search.css: the search box it opens (and the hub's own screens use)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter(include_in_schema=False)
_STATIC = Path(__file__).resolve().parents[1] / "static"


@router.get("/bar.js")
def bar_js() -> FileResponse:
    return FileResponse(
        _STATIC / "bar.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"}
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
