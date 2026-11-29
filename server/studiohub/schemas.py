"""Shared request-model pieces."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


def normalise_email(email: str) -> str:
    return email.strip().lower()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
