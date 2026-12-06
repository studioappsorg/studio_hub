"""Checking step inputs against an action's JSON Schema: the parts of JSON Schema that apps'
action inputs use (type, required, properties, additionalProperties, items, enum, const,
lengths, minimum/maximum, pattern, and the email and uri formats). Other keywords are ignored;
the app checks again when it's called.

When an automation is saved, values that are placeholders aren't known yet, so they pass the
type checks (`pending`): only required fields, unknown fields and fixed values are checked.
At run time everything is checked.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

_TYPES: dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "null": lambda v: v is None,
}
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _where(path: str) -> str:
    return path or "input"


def check(
    value: Any, schema: Any, *, pending: Callable[[Any], bool] | None = None, path: str = ""
) -> list[str]:
    """Problems with `value`, as "field: what's wrong". Empty when it fits."""
    if not isinstance(schema, dict):
        return []
    if pending is not None and pending(value):
        return []
    problems: list[str] = []
    expected = schema.get("type")
    if expected is not None:
        kinds = expected if isinstance(expected, list) else [expected]
        if not any(_TYPES.get(k, lambda _: True)(value) for k in kinds):
            return [f"{_where(path)}: should be {' or '.join(map(str, kinds))}"]
    if "const" in schema and value != schema["const"]:
        problems.append(f"{_where(path)}: should be {schema['const']!r}")
    if isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        allowed = ", ".join(repr(v) for v in schema["enum"][:10])
        problems.append(f"{_where(path)}: should be one of {allowed}")
    if isinstance(value, str):
        if isinstance(schema.get("minLength"), int) and len(value) < schema["minLength"]:
            problems.append(f"{_where(path)}: is too short")
        if isinstance(schema.get("maxLength"), int) and len(value) > schema["maxLength"]:
            problems.append(f"{_where(path)}: is too long (at most {schema['maxLength']})")
        if isinstance(schema.get("pattern"), str):
            try:
                if not re.search(schema["pattern"], value):
                    problems.append(f"{_where(path)}: isn't in the expected form")
            except re.error:
                pass
        fmt = schema.get("format")
        if fmt == "email" and not _EMAIL.match(value):
            problems.append(f"{_where(path)}: isn't an email address")
        if fmt in ("uri", "url") and not re.match(r"^https?://[^\s/]+", value):
            problems.append(f"{_where(path)}: isn't a web address")
    if isinstance(value, int | float) and not isinstance(value, bool):
        if isinstance(schema.get("minimum"), int | float) and value < schema["minimum"]:
            problems.append(f"{_where(path)}: should be at least {schema['minimum']}")
        if isinstance(schema.get("maximum"), int | float) and value > schema["maximum"]:
            problems.append(f"{_where(path)}: should be at most {schema['maximum']}")
    if isinstance(value, list):
        if isinstance(schema.get("minItems"), int) and len(value) < schema["minItems"]:
            problems.append(f"{_where(path)}: needs at least {schema['minItems']}")
        if isinstance(schema.get("maxItems"), int) and len(value) > schema["maxItems"]:
            problems.append(f"{_where(path)}: at most {schema['maxItems']}")
        for i, item in enumerate(value[:200]):
            problems += check(item, schema.get("items"), pending=pending, path=f"{path}.{i}".lstrip("."))
    if isinstance(value, dict):
        raw_props = schema.get("properties")
        props: dict[str, Any] = raw_props if isinstance(raw_props, dict) else {}
        for name in schema.get("required", []) if isinstance(schema.get("required"), list) else []:
            if name not in value:
                problems.append(f"{f'{path}.{name}'.lstrip('.')}: is needed")
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            where = f"{path}.{key}".lstrip(".")
            if key in props:
                problems += check(item, props[key], pending=pending, path=where)
            elif extra is False:
                problems.append(f"{where}: isn't a field of this action")
            elif isinstance(extra, dict):
                problems += check(item, extra, pending=pending, path=where)
    return problems
