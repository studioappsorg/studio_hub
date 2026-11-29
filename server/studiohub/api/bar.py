"""/_hub/bar.js and /_hub/bar.css: the slim bar every Studio app shows at the top."""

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
