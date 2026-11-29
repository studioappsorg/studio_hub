from __future__ import annotations

import pytest

from studiohub import usernames


@pytest.mark.parametrize("name", ["acme", "acme-bakery", "a1b", "abc-123-xyz", "a" * 40])
def test_valid(name: str) -> None:
    assert usernames.problem(name) is None


@pytest.mark.parametrize(
    "name",
    [
        "ab",
        "a" * 41,
        "1acme",
        "-acme",
        "acme-",
        "ac--me",
        "Acme",
        "ac_me",
        "ac.me",
        "acmé",
        "www",
        "mail",
        "ledger",
    ],
)
def test_invalid(name: str) -> None:
    assert usernames.problem(name) is not None


def test_suggest() -> None:
    assert usernames.suggest("Café Ré & Co.") == "cafe-re-co"
    assert usernames.suggest("  42 Acme Bakery!! ") == "acme-bakery"
    assert usernames.is_valid(usernames.suggest("Smith & Sons Plumbing Pty Ltd"))
