"""Serves the built web app (`web/dist`) from the same server as the API.

Any path that isn't under `/_hub/` and isn't a file in the build gets `index.html`,
so the app's own routes (/account, /account/users…) work on reload and from bookmarks.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import Settings
from .db import connect
from .security import new_nonce, page_policy

router = APIRouter(include_in_schema=False)
_RESERVED = ("_hub/", ".well-known/", "_studio/")

_NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>StudioHub</title>
<p style="font:16px system-ui;margin:3em">StudioHub is running, but the web app hasn't been built.
Run <code>npm run build</code> in <code>web/</code>, or use the Docker image.</p>"""


@router.get("/{path:path}")
def web_app(path: str, request: Request) -> Response:
    if path.startswith(_RESERVED):
        raise StarletteHTTPException(404)  # answered as problem JSON like any other API 404
    settings: Settings = request.app.state.settings
    root = settings.web_dir
    index = root / "index.html"
    if not index.is_file():
        return HTMLResponse(_NOT_BUILT)

    candidate = (root / path).resolve()
    if path and candidate.is_file() and candidate.is_relative_to(root.resolve()) and candidate != index:
        return FileResponse(candidate, headers={"Cache-Control": "no-cache"})
    # Your account and Appearance open in a box over whichever app someone's in.
    boxed = path == "me" or path.startswith("me/")
    nonce = new_nonce()
    policy = page_policy(nonce, setting_up=_setting_up(settings), boxed=boxed)
    html = index.read_text(encoding="utf-8").replace("<script>", f'<script nonce="{nonce}">')
    headers = {"Cache-Control": "no-cache", "Content-Security-Policy": policy}
    if boxed:
        headers["X-Frame-Options"] = "SAMEORIGIN"
    return HTMLResponse(html, headers=headers)


def _setting_up(settings: Settings) -> bool:
    if settings.hosted:
        return False
    conn = connect(settings.database_path)
    try:
        return conn.execute("SELECT 1 FROM accounts LIMIT 1").fetchone() is None
    finally:
        conn.close()
