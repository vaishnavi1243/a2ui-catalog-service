"""Helpers for authoring A2UI v1.0 catalog component schemas.

References point at the official `common_types.json` definitions so custom components
get the same data-binding semantics (literal, `{"path": ...}` binding, function call)
as standard ones. Nothing here invents protocol structures.
"""

from __future__ import annotations

from typing import Any

_COMMON = "common_types.json#/$defs/"


def ref(name: str, description: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"$ref": _COMMON + name}
    if description:
        out["description"] = description
    return out


def dynamic_string(description: str) -> dict[str, Any]:
    return ref("DynamicString", description)


def dynamic_number(description: str) -> dict[str, Any]:
    return ref("DynamicNumber", description)


def dynamic_value(description: str) -> dict[str, Any]:
    """Any value or a data-model binding (used for arrays/objects supplied via the data model)."""
    return ref("DynamicValue", description)


def weight() -> dict[str, Any]:
    return {"$ref": "#/$defs/Weight"}


def component_schema(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str] | None = None,
) -> dict[str, Any]:
    """Build a catalog entry: `component` const + properties.

    Unknown properties are rejected by the protocol's outer `Component` wrapper
    (`unevaluatedProperties: false`), exactly as for official components, so none is set here.
    """
    return {
        "type": "object",
        "description": description,
        "properties": {"component": {"const": name}, **properties, "weight": weight()},
        "required": ["component", *(required or [])],
    }
