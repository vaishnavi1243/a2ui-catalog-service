"""Validates components and A2UI v1.0 payloads against the generated catalog.

Built on the official `a2ui-core` schemas: the protocol's agent-to-renderer envelope and
common types are used as-is. `PayloadValidator.validate_component` alone does NOT reject
unsupported properties (that is enforced by the envelope's `unevaluatedProperties: false`), so
component checks run the official envelope-composition schema (ComponentCommon + the catalog
entry + unevaluatedProperties:false), then `PayloadValidator` for function calls.
Whole-surface checks (root, references, reachability, lifecycle) live in `surface.py`.
"""

from __future__ import annotations

import copy
import difflib
import re
from typing import Any

import referencing
from a2ui.core import (
    STRICT_VALIDATION,
    A2uiError,
    get_agent_to_renderer_schema_map,
    get_common_types_schema_map,
)
from a2ui.core.catalog import Catalog
from a2ui.core.validation import PayloadValidator, SchemaValidator, is_valid_uax31_identifier
from jsonschema.exceptions import ValidationError, best_match
from referencing.jsonschema import DRAFT202012

from .models import ValidationIssue, ValidationResult, property_schemas
from .surface import SurfaceChecker, valid_path

_PLACEHOLDER = [{"id": "root", "component": "Divider"}]  # stands in for components when checking an envelope
_PV_CODES = {"missing_field": "missing_required_property", "extra_field": "unsupported_property"}


def _path(parts) -> str:
    return "/" + "/".join(str(p) for p in parts) if parts else ""


def _leaf(err: ValidationError) -> ValidationError:
    """Descend into oneOf/anyOf branches to the most relevant concrete error."""
    return best_match(err.context) or err if err.context else err


def _under(path: str, prop: str) -> bool:
    return path == prop or path.startswith(prop + "/")


def _contains_call(value: Any) -> bool:
    if isinstance(value, dict):
        return "@call" in value or any(_contains_call(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_call(v) for v in value)
    return False


def _bad_paths(value: Any, where: str = "") -> list[tuple[str, str]]:
    """All data-binding paths ('@path', or template 'path') that are not valid JSON Pointers.

    Mirrors the SDK's own traversal (`validate_recursion_and_paths`) but reports every hit."""
    out: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for key in ("@path", "path"):
            if isinstance(value.get(key), str) and not valid_path(value[key]):
                out.append((f"{where}/{key}", value[key]))
        for k, v in value.items():
            out.extend(_bad_paths(v, f"{where}/{k}"))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            out.extend(_bad_paths(v, f"{where}/{i}"))
    return out


class CatalogValidator:
    def __init__(self, catalog_doc: dict[str, Any]) -> None:
        self.catalog_doc = catalog_doc
        self.version = catalog_doc["protocolVersion"]
        self.catalog_id = catalog_doc["catalogId"]
        self.known = set(catalog_doc["components"])

        self._envelope = get_agent_to_renderer_schema_map(self.version)
        common = get_common_types_schema_map(self.version)
        base = self._envelope["$id"].rsplit("/", 1)[0]
        cbase = catalog_doc["$id"].rsplit("/", 1)[0]
        self._wrapper_id = f"{base}/_component_check.json"
        self._catalog = Catalog.from_json(catalog_doc)
        self._flat_id = f"{cbase}/_validation_schema.json"
        resources = [
            # The SDK's self-contained form of the catalog: every component flattened into one closed object schema.
            (self._flat_id, {**self._catalog.validation_schema, "$id": self._flat_id}),
            (self._envelope["$id"], self._envelope),
            (common["$id"], common),
            (f"{cbase}/common_types.json", {**common, "$id": f"{cbase}/common_types.json"}),
            # The envelope's component list points at `$defs/anyComponent`. Components are checked one by one below
            # (with their real schemas), so the envelope check is told to accept any component object here;
            # otherwise a catalog without the stand-in component would reject every message.
            (f"{base}/catalog.json", {**catalog_doc, "$id": f"{base}/catalog.json",
                                       "$defs": {**catalog_doc.get("$defs", {}), "anyComponent": {"type": "object"}}}),
            (catalog_doc["$id"], catalog_doc),
        ]
        registry = referencing.Registry().with_resources(
            [(uri, DRAFT202012.create_resource(s)) for uri, s in resources]
        )
        self._registry = registry
        self._function_validator = PayloadValidator(self._catalog, STRICT_VALIDATION)
        self._surface = SurfaceChecker(self._catalog, self.catalog_id)
        self._message_defs = self._discover_message_defs()
        self._message_keys = set(self._message_defs)
        self._message_validators: dict[str, SchemaValidator] = {}
        self._component_validators: dict[str, SchemaValidator] = {}
        # Properties typed as the protocol's Action, per component (found from the catalog schema, not by name).
        self._action_props = {
            name: [p for p, s in property_schemas(schema).items() if str(s.get("$ref", "")).endswith("/$defs/Action")]
            for name, schema in catalog_doc["components"].items()
        }

    def _discover_message_defs(self) -> dict[str, str]:
        """Message key -> name of its definition in the protocol's agent-to-renderer schema."""
        out: dict[str, str] = {}
        for ref in self._envelope["oneOf"]:
            name = ref["$ref"].rsplit("/", 1)[1]
            for key in set(self._envelope["$defs"][name]["properties"]) - {"version"}:
                out[key] = name
        return out

    def _message_validator(self, key: str) -> SchemaValidator:
        if key not in self._message_validators:
            schema = {"$ref": f"{self._envelope['$id']}#/$defs/{self._message_defs[key]}"}
            self._message_validators[key] = SchemaValidator(schema, registry=self._registry)
        return self._message_validators[key]

    # ---- components -------------------------------------------------------------------
    def _validator_for(self, name: str) -> SchemaValidator:
        if name not in self._component_validators and "unevaluatedProperties" in self.catalog_doc["components"][name]:
            # The entry closes itself (a self-contained contract that lists exactly its own properties, with no
            # ComponentCommon mixin, e.g. ARKA's). The SDK's flattened form adds the canonical `id`/`component`
            # envelope and keeps the entry's own `unevaluatedProperties: false`, so nothing beyond the entry's
            # listed properties is accepted. Entries without their own closure keep the wrapper below.
            self._component_validators[name] = SchemaValidator(
                {"$ref": f"{self._flat_id}#/components/{name}"}, registry=self._registry
            )
        if name not in self._component_validators:
            schema = {
                "$id": self._wrapper_id,
                "allOf": [
                    {"$ref": "common_types.json#/$defs/ComponentCommon"},
                    {"$ref": f"catalog.json#/components/{name}"},
                ],
                "unevaluatedProperties": False,
            }
            self._component_validators[name] = SchemaValidator(schema, registry=self._registry)
        return self._component_validators[name]

    def _component_issues(self, comp: Any, prefix: str, surface_id: str | None = None) -> list[ValidationIssue]:
        issues = self._component_issues_raw(comp, prefix)
        cid = comp.get("id") if isinstance(comp, dict) and isinstance(comp.get("id"), str) else None
        for i in issues:
            i.component_id = i.component_id or cid
            i.surface_id = i.surface_id or surface_id
        return issues

    def _component_issues_raw(self, comp: Any, prefix: str) -> list[ValidationIssue]:
        if not isinstance(comp, dict):
            return [ValidationIssue(path=prefix, code="type_mismatch", message="Component must be an object.")]
        name = comp.get("component")
        if not isinstance(name, str):
            return [ValidationIssue(path=f"{prefix}/component", code="missing_required_property",
                                    message="'component' (the component name) is required and must be a string.")]
        if name not in self.known:
            hint = difflib.get_close_matches(name, self.known, n=3)
            msg = f"Unknown component '{name}'. Available: {', '.join(sorted(self.known))}."
            if hint:
                msg += f" Did you mean: {', '.join(hint)}?"
            return [ValidationIssue(path=f"{prefix}/component", code="unknown_component", message=msg)]

        issues: list[ValidationIssue] = []

        cid = comp.get("id")
        if isinstance(cid, str) and not is_valid_uax31_identifier(cid):
            issues.append(ValidationIssue(
                path=f"{prefix}/id", code="invalid_component_id",
                message=f"Component id '{cid}' must be a valid UAX #31 identifier "
                        "(letters, digits and underscores; not starting with a digit; no hyphens or spaces)."))

        for where, bad in _bad_paths({k: v for k, v in comp.items() if k not in ("id", "component")}):
            issues.append(ValidationIssue(
                path=f"{prefix}{where}", code="invalid_data_binding_path",
                message=f"{name}: invalid data binding path '{bad}'. Paths must be JSON Pointers such as '/user/name' "
                        "('~' must be escaped as '~0' and '/' as '~1')."))

        errors = sorted(self._validator_for(name).iter_errors(comp), key=lambda e: list(e.absolute_path))
        # unevaluatedProperties also flags valid properties whenever a sibling subschema fails,
        # so report unsupported properties only when nothing else is wrong.
        if any(e.validator != "unevaluatedProperties" for e in errors):
            errors = [e for e in errors if e.validator != "unevaluatedProperties"]
        schema_issues: list[ValidationIssue] = []
        for err in errors:
            schema_issues.extend(self._translate(err, name, prefix))

        # Properties where a precise protocol-aware error replaces the schema's generic "not valid under
        # any of the given schemas": actions, and anything containing a function call.
        replaced: dict[str, list[ValidationIssue]] = {}
        for prop in self._action_props.get(name, []):
            if prop in comp:
                found = self._action_issues(name, comp[prop], f"{prefix}/{prop}")
                if found:
                    replaced[f"{prefix}/{prop}"] = found
        call_props = [k for k, v in comp.items() if k not in replaced and _contains_call(v)]
        if call_props:
            for issue in self._function_issues(comp, prefix):
                prop = "/".join(issue.path.split("/")[: len(prefix.split("/")) + 1])
                if prop.rsplit("/", 1)[-1] in call_props:
                    replaced.setdefault(prop, []).append(issue)
        for prop, found in replaced.items():
            schema_issues = [i for i in schema_issues if not _under(i.path, prop)]
            issues.extend(found)
        issues.extend(schema_issues)

        if not issues:  # nothing else wrong: let the SDK check function calls and anything else it knows
            issues.extend(self._function_issues(comp, prefix))
        return issues

    def _function_issues(self, comp: dict[str, Any], prefix: str) -> list[ValidationIssue]:
        try:
            self._function_validator.validate_component(copy.deepcopy(comp))
            return []
        except A2uiError as exc:
            out = []
            for d in getattr(exc, "details", None) or []:
                parts = (d.path or "").split(".")  # components.<id>.<property>[.<nested>...]
                where = "/" + "/".join(parts[2:]) if len(parts) > 2 else ""
                if d.code == "invalid_identifier":
                    continue  # reported by the dedicated id check
                msg = f"{comp.get('component')}.{parts[2] if len(parts) > 2 else ''}: {d.message.rstrip('.')}."
                if d.code == "unrecognized_function":
                    msg += f" Available functions: {', '.join(sorted(self._catalog.functions))}."
                out.append(ValidationIssue(path=f"{prefix}{where}", code=_PV_CODES.get(d.code, d.code), message=msg))
            if not out:
                out.append(ValidationIssue(path=prefix, code="invalid_component", message=str(exc)))
            return out

    @staticmethod
    def _action_issues(name: str, action: Any, where: str) -> list[ValidationIssue]:
        if not isinstance(action, dict):
            return [ValidationIssue(path=where, code="invalid_action",
                                    message=f"{name}: action must be an object with 'event' or 'functionCall'.")]
        has_event, has_fn = "event" in action, "functionCall" in action
        if has_event and has_fn:
            return [ValidationIssue(path=where, code="invalid_action",
                                    message=f"{name}: action must have either 'event' or 'functionCall', not both.")]
        if not has_event and not has_fn:
            return [ValidationIssue(path=where, code="invalid_action",
                                    message=f"{name}: action must contain 'event' (agent event) or 'functionCall' (function call).")]
        if has_event:
            ev = action["event"]
            if not isinstance(ev, dict) or not isinstance(ev.get("name"), str) or not ev["name"]:
                return [ValidationIssue(path=f"{where}/event/name", code="invalid_action",
                                        message=f"{name}: action.event requires a non-empty string 'name'.")]
        return []  # a functionCall's function name and arguments are checked by the function validation

    @staticmethod
    def _translate(err: ValidationError, name: str, prefix: str) -> list[ValidationIssue]:
        where = prefix + _path(err.absolute_path)
        if err.validator == "required":
            missing = re.findall(r"'([^']+)'", err.message)[0]
            return [ValidationIssue(path=f"{where}/{missing}", code="missing_required_property",
                                    message=f"{name}: required property '{missing}' is missing.")]
        if err.validator == "unevaluatedProperties":
            props = re.findall(r"'([^']+)'", err.message)
            return [ValidationIssue(path=f"{where}/{p}", code="unsupported_property",
                                    message=f"{name}: property '{p}' is not supported by this component.") for p in props]
        leaf = _leaf(err)
        lwhere = prefix + _path(leaf.absolute_path)
        code = {"type": "type_mismatch", "enum": "invalid_enum_value", "const": "invalid_value"}.get(leaf.validator, "invalid_value")
        return [ValidationIssue(path=lwhere, code=code, message=f"{name}: {leaf.message}")]

    def validate_component(self, comp: Any) -> ValidationResult:
        issues = self._component_issues(comp, "")
        return ValidationResult(valid=not issues, errors=issues, checked_components=1)

    # ---- payloads ---------------------------------------------------------------------
    def validate_payload(self, payload: Any, *, partial: bool = False) -> ValidationResult:
        messages = payload if isinstance(payload, list) else [payload]
        indexed = isinstance(payload, list)
        issues: list[ValidationIssue] = []
        checked = 0
        if not messages:
            issues.append(ValidationIssue(path="", code="invalid_payload", message="Payload must contain at least one message."))
        for i, msg in enumerate(messages):
            prefix = f"/{i}" if indexed else ""
            if not isinstance(msg, dict):
                issues.append(ValidationIssue(path=prefix, code="type_mismatch", message="Each message must be an object."))
                continue
            if msg.get("version") != self.version:
                issues.append(ValidationIssue(path=f"{prefix}/version", code="invalid_version",
                                              message=f"'version' must be '{self.version}', got {msg.get('version')!r}."))
            present = self._message_keys & set(msg)
            if not present:
                issues.append(ValidationIssue(path=prefix, code="unknown_message",
                                              message=f"Message must contain one of: {', '.join(sorted(self._message_keys))}."))
                continue
            # Envelope check with components stubbed out; real components are checked individually below.
            probe = copy.deepcopy(msg)
            comp_holder = next((probe[k] for k in ("updateComponents", "createSurface") if isinstance(probe.get(k), dict)), None)
            real = comp_holder.get("components") if comp_holder is not None else None
            if comp_holder is not None and isinstance(real, list):
                comp_holder["components"] = _PLACEHOLDER
            # Validate against the one message definition it claims to be, so errors name the real problem.
            for err in self._message_validator(sorted(present)[0]).iter_errors(probe):
                leaf = _leaf(err)
                if msg.get("version") != self.version and "version" in leaf.message + _path(leaf.absolute_path):
                    continue
                issues.append(ValidationIssue(path=prefix + _path(leaf.absolute_path), code="invalid_message", message=leaf.message))
            cs = msg.get("createSurface")
            cid = cs.get("catalogId") if isinstance(cs, dict) else None
            if cid is not None and cid != self.catalog_id:
                issues.append(ValidationIssue(path=f"{prefix}/createSurface/catalogId", code="catalog_mismatch",
                                              message=f"catalogId '{cid}' does not match this catalog '{self.catalog_id}'."))
            if isinstance(real, list):
                kind = next(k for k in ("updateComponents", "createSurface") if k in msg)
                sid = comp_holder.get("surfaceId") if isinstance(comp_holder.get("surfaceId"), str) else None
                ids: set[str] = set()
                for j, comp in enumerate(real):
                    base = f"{prefix}/{kind}/components/{j}"
                    checked += 1
                    issues.extend(self._component_issues(comp, base, sid))
                    cid_ = comp.get("id") if isinstance(comp, dict) else None
                    if isinstance(cid_, str):
                        if cid_ in ids:
                            issues.append(ValidationIssue(path=f"{base}/id", code="duplicate_id", component_id=cid_, surface_id=sid,
                                                          message=f"Duplicate component id '{cid_}' within one message."))
                        ids.add(cid_)

        issues.extend(self._surface.check(messages, partial=partial, indexed=indexed))
        if not issues and all(isinstance(m, dict) for m in messages):
            issues.extend(self._surface.backstop(messages, partial=partial))
        return ValidationResult(valid=not issues, errors=issues, checked_components=checked)
