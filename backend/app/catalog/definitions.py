"""Turns an API request into a safe ComponentDefinition and proves it works in the catalog.

Registration accepts DATA only. Nothing here executes caller-supplied code; renderer metadata is descriptive.
"""

from __future__ import annotations

import json
from typing import Any

from a2ui.core import analyze_regex
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError


from .builder import CatalogBuilder
from .config import CatalogConfig
from .models import ComponentCreate, ComponentDefinition, ComponentKind, ComponentSource
from .registry import ComponentRegistry
from .schema_helpers import component_schema
from .validator import CatalogValidator

RESERVED_NAMES = {"Surface"}  # the protocol's reserved canonical container component
ALLOWED_SCHEMA_KEYS = {"type", "description", "properties", "required"}
RESERVED_PROPERTIES = {"component", "id", "weight", "accessibility", "metadata", "catalogId"}
FORBIDDEN_KEYWORDS = {"$id", "$schema", "$anchor", "$dynamicRef", "$dynamicAnchor", "$vocabulary", "$defs", "definitions"}
ALLOWED_COMMON_REFS = {
    "DynamicString", "DynamicNumber", "DynamicBoolean", "DynamicValue", "DynamicStringList",
    "DataBinding", "FunctionCall", "Child", "ChildList", "ComponentId", "Action", "CheckRule",
}
MAX_SCHEMA_BYTES = 50_000
MAX_DEPTH = 20
_PROP_NAME = __import__("re").compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


class DefinitionError(ValueError):
    """The submitted definition is not acceptable. `problems` lists every reason."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


def _walk(node: Any, problems: list[str], where: str = "schema", depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        problems.append(f"{where}: nested deeper than {MAX_DEPTH} levels.")
        return
    if isinstance(node, dict):
        for key, value in node.items():
            here = f"{where}.{key}"
            if key in FORBIDDEN_KEYWORDS:
                problems.append(f"{here}: keyword '{key}' is not allowed in a component schema.")
            elif key == "$ref":
                ok = isinstance(value, str) and value.startswith("common_types.json#/$defs/") and value.rsplit("/", 1)[1] in ALLOWED_COMMON_REFS
                if not ok:
                    problems.append(
                        f"{here}: $ref {value!r} is not allowed. Use 'common_types.json#/$defs/<Name>' with Name in: "
                        f"{', '.join(sorted(ALLOWED_COMMON_REFS))}."
                    )
            elif key == "pattern" and isinstance(value, str):
                result = analyze_regex(value)
                if not result.ok:
                    problems.append(f"{here}: regular expression {value!r} is rejected ({result.detail or result.reason}).")
            _walk(value, problems, here, depth + 1)
    elif isinstance(node, list):
        for i, item in enumerate(node):
            _walk(item, problems, f"{where}[{i}]", depth + 1)


def build_definition(create: ComponentCreate) -> ComponentDefinition:
    """Normalise and check a create request; returns the full catalog-format definition (source=api)."""
    problems: list[str] = []
    name, raw = create.name, create.schema_

    if name in RESERVED_NAMES:
        problems.append(f"name: '{name}' is reserved by the A2UI protocol.")
    if len(json.dumps(raw)) > MAX_SCHEMA_BYTES:
        problems.append(f"schema: larger than {MAX_SCHEMA_BYTES} bytes.")

    extra = sorted(set(raw) - ALLOWED_SCHEMA_KEYS)
    if extra:
        problems.append(f"schema: unsupported top-level key(s) {extra}. Allowed: {sorted(ALLOWED_SCHEMA_KEYS)}.")
    if raw.get("type", "object") != "object":
        problems.append("schema.type must be 'object'.")
    props = raw.get("properties")
    if not isinstance(props, dict):
        problems.append("schema.properties is required and must be an object of property schemas.")
        props = {}
    required = raw.get("required", [])
    if not isinstance(required, list) or not all(isinstance(r, str) for r in required):
        problems.append("schema.required must be a list of property names.")
        required = []
    if raw.get("description") is not None and not isinstance(raw["description"], str):
        problems.append("schema.description must be a string.")

    props = dict(props)
    # Tolerate the round trip of GET /components/{name}: strip the parts the service adds itself.
    if props.get("component") == {"const": name}:
        props.pop("component")
    if props.get("weight") == {"$ref": "#/$defs/Weight"}:
        props.pop("weight")
    required = [r for r in required if r != "component"]

    for p, s in props.items():
        if p in RESERVED_PROPERTIES or p.startswith("@"):
            problems.append(f"schema.properties.{p}: '{p}' is reserved by the protocol and cannot be declared.")
        elif not _PROP_NAME.match(p):
            problems.append(f"schema.properties.{p}: property names must match [A-Za-z_][A-Za-z0-9_]* (max 64 chars).")
        if not isinstance(s, dict):
            problems.append(f"schema.properties.{p}: must be a JSON Schema object.")
    for r in required:
        if r not in props:
            problems.append(f"schema.required: '{r}' is not a declared property.")
    if len(set(required)) != len(required):
        problems.append("schema.required contains duplicates.")

    _walk(props, problems, "schema.properties")
    for ex in create.examples:
        shown = ex.component.get("component")
        if shown != name:
            problems.append(f"examples['{ex.title}']: an example must use component '{name}', got {shown!r}.")
    if problems:
        raise DefinitionError(problems)

    description = raw.get("description") or create.description
    entry = component_schema(name, description, props, required)
    try:
        Draft202012Validator.check_schema(entry)
    except SchemaError as exc:
        raise DefinitionError([f"schema is not valid JSON Schema 2020-12: {exc.message}"]) from exc

    return ComponentDefinition(
        name=name, description=create.description, schema=entry, category=create.category, tags=create.tags,
        examples=create.examples, version=create.version, kind=ComponentKind.CUSTOM, renderer=create.renderer,
        source=ComponentSource.API,
    )


def verify_in_catalog(
    candidate: ComponentDefinition, existing: ComponentRegistry, settings: CatalogConfig, replacing: str | None = None
) -> None:
    """Dry run: generate the catalog with the candidate added and validate its examples. Raises DefinitionError.

    Nothing is mutated; `existing` is only read."""
    trial = ComponentRegistry()
    trial.register_many([d for d in existing.list() if d.name != replacing])  # `replacing`: a new version of that component
    trial.register(candidate)
    try:
        validator = CatalogValidator(CatalogBuilder(trial, settings).build())
    except Exception as exc:  # the SDK refuses a catalog it cannot load
        raise DefinitionError([f"the catalog cannot be generated with this component: {exc}"]) from exc

    problems = []
    for ex in candidate.examples:
        result = validator.validate_component(ex.component)
        for e in result.errors:
            problems.append(f"examples['{ex.title}']{e.path}: {e.message}")
    if problems:
        raise DefinitionError(problems)
