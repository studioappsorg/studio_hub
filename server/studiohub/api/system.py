"""/_hub/health: is the hub up, and which version is it."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from .. import __version__

router = APIRouter(tags=["System"])


@router.get("/health", summary="Health check")
def health() -> dict[str, Any]:
    """Public. Used by Docker's health check and the gateway."""
    return {"status": "ok", "version": __version__}
