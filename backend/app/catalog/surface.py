"""Surface-level checks for A2UI v1.0 payloads: lifecycle, root, references, reachability, cycles.

Reuses the official SDK for the protocol semantics it owns:
  * `ComponentModel.get_child_references` decides which properties are component references
    (children lists, templates, `child`, tab children, ...), driven by the catalog schema.
  * `RELAXED_PATH_PATTERN` and `is_valid_uax31_identifier` define valid paths and ids.
  * `MessageProcessor` + `validate_topology` run last as an authoritative backstop.

The SDK validators raise on the FIRST problem, with no structured component ids. This module
walks the same graph so ALL problems are reported with component id, surface id and path.
The backstop still catches anything the SDK knows that this module does not (composition
constraints, depth limits, metadata, ...); its errors are reported with an `sdk_` code prefix.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from a2ui.core import (
    STRICT_VALIDATION,
    A2uiError,
    MessageProcessor,
    MessageProcessorOptions,
    ValidationConfig,
)
from a2ui.core.catalog import Catalog
from a2ui.core.state.component_model import ComponentModel
from a2ui.core.state.validation_helpers import RELAXED_PATH_PATTERN

from .models import ValidationIssue

ROOT_ID = "root"
LIFECYCLE_KEYS = ("createSurface", "updateComponents", "updateDataModel", "deleteSurface")
# Per-batch checks are deferred to the final whole-surface check, so streamed updates are accepted.
_DEFERRED = ValidationConfig(allow_orphan_components=True, allow_dangling_references=True, allow_missing_root=True)


def pointer(field: str) -> str:
    """'tabs[0].child' -> '/tabs/0/child' (SDK field notation to JSON pointer)."""
    return "/" + re.sub(r"\[(\d+)\]", r".\1", field).replace(".", "/").lstrip("/")


def valid_path(path: str) -> bool:
    return RELAXED_PATH_PATTERN.fullmatch(path) is not None


class SurfaceChecker:
    def __init__(self, catalog: Catalog, catalog_id: str) -> None:
        self.catalog = catalog
        self.catalog_id = catalog_id

    # ---- public ---------------------------------------------------------------------
    def check(self, messages: list[Any], *, partial: bool, indexed: bool) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        surfaces: dict[str, dict[str, tuple[dict[str, Any], str]]] = {}  # surface -> id -> (component, location)

        for i, msg in enumerate(messages):
            if not isinstance(msg, dict):
                continue
            pre = f"/{i}" if indexed else ""

            body = msg.get("createSurface")
            if isinstance(body, dict) and isinstance(body.get("surfaceId"), str):
                sid = body["surfaceId"]
                if sid in surfaces:
                    issues.append(ValidationIssue(
                        code="duplicate_surface", surface_id=sid, path=f"{pre}/createSurface/surfaceId",
                        message=f"Surface '{sid}' was already created in this payload; delete it first or use a new surfaceId."))
                else:
                    surfaces[sid] = {}
                self._add(surfaces[sid], body.get("components"), f"{pre}/createSurface")
                continue

            body = msg.get("updateComponents")
            if isinstance(body, dict) and isinstance(body.get("surfaceId"), str):
                sid = body["surfaceId"]
                if sid not in surfaces:
                    if not partial:
                        issues.append(self._unknown_surface(sid, f"{pre}/updateComponents/surfaceId", "updateComponents"))
                    surfaces[sid] = {}
                self._add(surfaces[sid], body.get("components"), f"{pre}/updateComponents")
                continue

            body = msg.get("updateDataModel")
            if isinstance(body, dict) and isinstance(body.get("surfaceId"), str):
                sid = body["surfaceId"]
                if sid not in surfaces and not partial:
                    issues.append(self._unknown_surface(sid, f"{pre}/updateDataModel/surfaceId", "updateDataModel"))
                p = body.get("path")
                if isinstance(p, str) and not valid_path(p):
                    issues.append(ValidationIssue(
                        code="invalid_data_model_path", surface_id=sid, path=f"{pre}/updateDataModel/path",
                        message=f"Invalid data model path '{p}': must be a JSON Pointer (e.g. '/user/name')."))
                continue

            body = msg.get("deleteSurface")
            if isinstance(body, dict) and isinstance(body.get("surfaceId"), str):
                sid = body["surfaceId"]
                if sid in surfaces:
                    del surfaces[sid]
                elif not partial:
                    issues.append(self._unknown_surface(sid, f"{pre}/deleteSurface/surfaceId", "deleteSurface"))

        if not partial:
            for sid, comps in surfaces.items():
                if comps:  # a surface with no components yet is legal: they may arrive in a later message
                    issues.extend(self._topology(sid, comps))
        return issues

    def backstop(self, messages: list[Any], *, partial: bool) -> list[ValidationIssue]:
        """Run the official MessageProcessor over the lifecycle messages; map its first error, if any."""
        msgs = [copy.deepcopy(m) for m in messages if isinstance(m, dict) and any(k in m for k in LIFECYCLE_KEYS)]
        if not msgs:
            return []
        if partial:  # fragments rely on surfaces created elsewhere; give the processor a stand-in
            created = {m["createSurface"].get("surfaceId") for m in msgs if isinstance(m.get("createSurface"), dict)}
            wanted = {
                body.get("surfaceId")
                for m in msgs
                for key in ("updateComponents", "updateDataModel", "deleteSurface")
                if isinstance(body := m.get(key), dict)
            } - created
            msgs = [
                {"version": m_version(messages), "createSurface": {"surfaceId": s, "catalogId": self.catalog_id}}
                for s in sorted(x for x in wanted if isinstance(x, str))
            ] + msgs
        proc = MessageProcessor([self.catalog], options=MessageProcessorOptions(validation_config=_DEFERRED))
        try:
            proc.process_messages(msgs)
            if not partial:
                for surface in proc.model.surfaces.values():
                    surface.components_model.validate_topology(STRICT_VALIDATION)
        except A2uiError as exc:
            return self._map_sdk_error(exc)
        return []

    # ---- internals ------------------------------------------------------------------
    @staticmethod
    def _unknown_surface(sid: str, path: str, kind: str) -> ValidationIssue:
        return ValidationIssue(
            code="unknown_surface", surface_id=sid, path=path,
            message=f"{kind} targets surface '{sid}', but no createSurface for it precedes this message. "
                    "Send createSurface first, or set partial=true to validate a fragment.")

    @staticmethod
    def _add(store: dict, components: Any, base: str) -> None:
        if isinstance(components, list):
            for j, comp in enumerate(components):
                if isinstance(comp, dict) and isinstance(comp.get("id"), str):
                    store[comp["id"]] = (comp, f"{base}/components/{j}")  # later definitions replace earlier ones

    def _refs(self, cid: str, comp: dict[str, Any], ids: set[str]) -> list[tuple[str, str]]:
        try:
            props = {k: v for k, v in comp.items() if k not in ("id", "component")}
            return list(ComponentModel(cid, comp["component"], self.catalog, props).get_child_references(known_component_ids=ids))
        except Exception:  # unknown component type or malformed property: reported by component checks
            return []

    def _topology(self, sid: str, comps: dict[str, tuple[dict[str, Any], str]]) -> list[ValidationIssue]:
        ids = set(comps)
        issues: list[ValidationIssue] = []
        edges: dict[str, list[str]] = {}

        if ROOT_ID not in ids:
            any_loc = next(iter(comps.values()))[1]
            issues.append(ValidationIssue(
                code="missing_root", surface_id=sid, path=any_loc.rsplit("/", 1)[0],
                message=f"Surface '{sid}' has no component with id '{ROOT_ID}'. Exactly one component must have id '{ROOT_ID}'."))

        for cid, (comp, loc) in comps.items():
            for ref, field in self._refs(cid, comp, ids):
                if ref == cid:
                    issues.append(ValidationIssue(
                        code="self_reference", component_id=cid, surface_id=sid, reference=ref, path=f"{loc}{pointer(field)}",
                        message=f"Component '{cid}' references itself in '{field}'."))
                elif ref not in ids:
                    issues.append(ValidationIssue(
                        code="dangling_reference", component_id=cid, surface_id=sid, reference=ref, path=f"{loc}{pointer(field)}",
                        message=f"Component '{cid}' references '{ref}' in '{field}', but no component has that id."))
                else:
                    edges.setdefault(cid, []).append(ref)

        issues.extend(self._cycles(sid, comps, edges))

        if ROOT_ID in ids:  # without a root, reachability is meaningless; missing_root already reported
            seen, todo = {ROOT_ID}, [ROOT_ID]
            while todo:
                for nxt in edges.get(todo.pop(), []):
                    if nxt not in seen:
                        seen.add(nxt)
                        todo.append(nxt)
            for cid in comps:
                if cid not in seen:
                    issues.append(ValidationIssue(
                        code="orphan_component", component_id=cid, surface_id=sid, path=comps[cid][1],
                        message=f"Component '{cid}' is not reachable from '{ROOT_ID}'. Reference it from a parent or remove it."))
        return issues

    @staticmethod
    def _cycles(sid: str, comps: dict, edges: dict[str, list[str]]) -> list[ValidationIssue]:
        issues, state = [], {}  # state: 1 = on the current path, 2 = finished
        for start in comps:
            if start in state:
                continue
            stack = [(start, iter(edges.get(start, [])))]
            path = [start]
            state[start] = 1
            while stack:
                node, it = stack[-1]
                nxt = next(it, None)
                if nxt is None:
                    state[node] = 2
                    stack.pop()
                    path.pop()
                elif state.get(nxt) == 1:
                    cyc = " -> ".join([*path[path.index(nxt):], nxt])
                    issues.append(ValidationIssue(
                        code="circular_reference", component_id=node, surface_id=sid, reference=nxt, path=comps[node][1],
                        message=f"Circular reference: {cyc}."))
                elif nxt not in state:
                    state[nxt] = 1
                    path.append(nxt)
                    stack.append((nxt, iter(edges.get(nxt, []))))
        return issues

    @staticmethod
    def _map_sdk_error(exc: A2uiError) -> list[ValidationIssue]:
        sid = getattr(exc, "surface_id", None)
        out = []
        for d in getattr(exc, "details", None) or []:
            m = re.match(r"components\.([^.]+)", d.path or "")
            out.append(ValidationIssue(
                code=f"sdk_{d.code}", message=d.message, path=getattr(exc, "path", None) or d.path or "",
                component_id=m.group(1) if m else None, surface_id=d.surface_id or sid))
        if out:
            return out
        m = re.search(r"[Cc]omponent '([^']+)'", str(exc))
        name = re.sub(r"(?<!^)(?=[A-Z])", "_", type(exc).__name__.removeprefix("A2ui")).lower()
        return [ValidationIssue(code=f"sdk_{name}", message=str(exc), path=getattr(exc, "path", None) or "",
                                component_id=m.group(1) if m else None, surface_id=sid)]


def m_version(messages: list[Any]) -> str:
    return next((m["version"] for m in messages if isinstance(m, dict) and isinstance(m.get("version"), str)), "1.0")
