"""Placeholders in automation step inputs (design §6.1): `{{event.customer.email}}`,
`{{steps.contact.contact_id}}`, with three filters and nothing else, so there's no code.

    {{event.email | lower}}
    {{event.name | default: "friend"}}
    {{event.occurred_at | date}}                 2026-12-05
    {{event.occurred_at | date: "%d %b %Y"}}     05 Dec 2026

`event.X` looks in the event's data first, then its envelope (`id`, `type`, `app`,
`occurred_at`, `actor`), so `{{event.number}}` is the invoice number and `{{event.type}}` is
"invoice.paid" unless the data has a `type` of its own. Lists are reached by position:
`{{event.items.0.name}}`.

A value that is exactly one placeholder keeps its type (a number stays a number, a list a
list). Anywhere else the value is written into the text. A placeholder with nothing behind it
gives no value: the field is left out (so a required field shows as missing), or blank inside
text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

ROOTS = ("event", "steps")
FILTERS = ("default", "lower", "date")
MAX_DEPTH = 8

_TAG = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
_PATH = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*(\.[A-Za-z0-9_-]+){0,9}$")
_FILTER = re.compile(r"""^([a-z]+)\s*(?::\s*("(?:[^"\\]|\\.)*"|'[^']*'|-?\d+(?:\.\d+)?))?$""")
_DATE_FORMAT = re.compile(r"^[%A-Za-z0-9 ,./:\-]{1,40}$")
_SAFE_DIRECTIVES = set("aAbBdHIjmMpSyYZz%")


class PlaceholderError(ValueError):
    """A placeholder that can't be used: bad syntax, an unknown filter or a date that isn't one."""


@dataclass(frozen=True)
class Filter:
    name: str
    arg: Any = None


@dataclass(frozen=True)
class Placeholder:
    path: tuple[str, ...]
    filters: tuple[Filter, ...]
    text: str

    @property
    def root(self) -> str:
        return self.path[0]


def _split_pipes(inner: str) -> list[str]:
    parts, current, quote = [], "", ""
    for char in inner:
        if quote:
            current += char
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
            current += char
        elif char == "|":
            parts.append(current)
            current = ""
        else:
            current += char
    if quote:
        raise PlaceholderError("A quote isn't closed")
    parts.append(current)
    return [p.strip() for p in parts]


def _arg(raw: str | None) -> Any:
    if raw is None:
        return None
    if raw[0] == '"':
        return raw[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if raw[0] == "'":
        return raw[1:-1]
    return float(raw) if "." in raw else int(raw)


def parse_one(inner: str) -> Placeholder:
    parts = _split_pipes(inner)
    path_text = parts[0]
    if not _PATH.match(path_text):
        raise PlaceholderError(f"{{{{{inner.strip()}}}}} isn't a placeholder (try {{{{event.email}}}})")
    path = tuple(path_text.split("."))
    if path[0] not in ROOTS:
        raise PlaceholderError(f"Placeholders start with event. or steps., not {path[0]}.")
    if path[0] == "steps" and len(path) < 2:
        raise PlaceholderError("Name the step: {{steps.<name>.<field>}}")
    if len(path) < 2:
        raise PlaceholderError("Name a field: {{event.<field>}}")
    filters = []
    for raw in parts[1:]:
        match = _FILTER.match(raw)
        if not match or match.group(1) not in FILTERS:
            raise PlaceholderError(f"Unknown filter {raw!r}: use default, lower or date")
        name, arg = match.group(1), _arg(match.group(2))
        if name == "lower" and arg is not None:
            raise PlaceholderError("lower takes nothing after it")
        if name == "default" and arg is None:
            raise PlaceholderError('default needs a value, e.g. default: "friend"')
        if name == "date" and arg is not None and not _date_format_ok(arg):
            raise PlaceholderError('date takes a format like "%d %b %Y"')
        filters.append(Filter(name, arg))
    return Placeholder(path, tuple(filters), inner.strip())


def _date_format_ok(arg: Any) -> bool:
    return isinstance(arg, str) and bool(_DATE_FORMAT.match(arg)) and _safe_format(arg)


def _safe_format(fmt: str) -> bool:
    directives = re.findall(r"%(.)", fmt)
    return all(d in _SAFE_DIRECTIVES for d in directives) and not fmt.endswith("%")


def find(value: Any, depth: int = 0) -> list[Placeholder]:
    """Every placeholder in an input value (text, or text inside lists and objects)."""
    if depth > MAX_DEPTH:
        raise PlaceholderError("Too deeply nested")
    if isinstance(value, str):
        if "{{" not in value:
            return []
        found = [parse_one(m.group(1)) for m in _TAG.finditer(value)]
        if value.count("{{") != len(found):
            raise PlaceholderError("A {{ isn't closed with }}")
        return found
    if isinstance(value, dict):
        return [p for v in value.values() for p in find(v, depth + 1)]
    if isinstance(value, list):
        return [p for v in value for p in find(v, depth + 1)]
    return []


# ----------------------------------------------------------------------------------- filling in


def lookup(context: dict[str, Any], path: tuple[str, ...]) -> Any:
    """The value at `path`, or None. `event` falls back to the envelope (see the module note)."""
    if path[0] == "event":
        event = context.get("event") or {}
        data = event.get("data") or {}
        head = path[1]
        current: Any = data[head] if isinstance(data, dict) and head in data else event.get(head)
        rest = path[2:]
    else:
        current = context.get(path[0])
        rest = path[1:]
    for part in rest:
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return None
    return current


def _as_date(value: Any) -> date:
    if isinstance(value, datetime | date):
        return value
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        pass
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise PlaceholderError(f"{text[:40]!r} isn't a date") from exc


def apply(placeholder: Placeholder, context: dict[str, Any]) -> Any:
    value = lookup(context, placeholder.path)
    for f in placeholder.filters:
        if f.name == "default":
            if value is None or value == "":
                value = f.arg
        elif f.name == "lower":
            if value is not None:
                value = str(value).lower()
        elif f.name == "date" and value is not None and value != "":
            value = _as_date(value).strftime(f.arg or "%Y-%m-%d")
    return value


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict | list):
        import json

        return json.dumps(value, ensure_ascii=False)
    return str(value)


_MISSING = object()


def render(value: Any, context: dict[str, Any], depth: int = 0) -> Any:
    """An input value with its placeholders filled in. Fields with no value are left out."""
    result = _render(value, context, depth)
    return None if result is _MISSING else result


def _render(value: Any, context: dict[str, Any], depth: int) -> Any:
    if depth > MAX_DEPTH:
        raise PlaceholderError("Too deeply nested")
    if isinstance(value, str):
        if "{{" not in value:
            return value
        whole = _TAG.fullmatch(value.strip())
        if whole and value.strip().count("{{") == 1:
            filled = apply(parse_one(whole.group(1)), context)
            return _MISSING if filled is None else filled
        return _TAG.sub(lambda m: _text(apply(parse_one(m.group(1)), context)), value)
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            filled = _render(item, context, depth + 1)
            if filled is not _MISSING:
                out[key] = filled
        return out
    if isinstance(value, list):
        return [None if (f := _render(v, context, depth + 1)) is _MISSING else f for v in value]
    return value
