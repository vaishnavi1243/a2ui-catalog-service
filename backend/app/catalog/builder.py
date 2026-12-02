"""Generates the A2UI v1.0 catalog document from the registry (no hand-maintained JSON)."""

from __future__ import annotations

import copy
import json
from typing import Any

from .config import CatalogConfig
from .models import ComponentKind
from .registry import ComponentRegistry
from .standard import official_catalog_document

EXTENSION_KEY = "x-catalogService"  # vendor extension; ignored by A2UI renderers/validators


class CatalogBuilder:
    def __init__(self, registry: ComponentRegistry, settings: CatalogConfig) -> None:
        self.registry = registry
        self.settings = settings

    def instructions(self) -> str:
        """LLM-facing guidance: official basic-catalog guidance + generated per-component usage."""
        preamble = getattr(self.settings, "instructions_preamble", None)
        if preamble is None:
            preamble = official_catalog_document(self.settings.protocol_version).get("instructions", "")
        lines = [preamble.rstrip(), "", "## Components available in this catalog", ""]
        for d in self.registry.list():
            req, opt = d.required_properties, d.optional_properties
            lines.append(f"### {d.name} ({d.kind}, category: {d.category})")
            lines.append(d.description)
            if d.deprecation:
                hint = f" Use {d.deprecation.replaced_by} instead." if d.deprecation.replaced_by else ""
                lines.append(f"- DEPRECATED: {d.deprecation.reason}{hint} Do not use it in new surfaces.")
            lines.append(f"- Required properties: {', '.join(req) or 'none'}")
            lines.append(f"- Optional properties: {', '.join(opt) or 'none'}")
            if d.platform_owned:
                lines.append("- Platform-owned: the platform adds this component after validation; do not create it.")
            for prop, meta in d.property_meta.items():
                notes = [n for n in (
                    meta.description,
                    f"binding: {meta.binding}" if meta.binding else None,
                    "platform-owned: do not set" if meta.platform_owned else None,
                ) if n]
                if notes:
                    lines.append(f"  - `{prop}`: {'; '.join(notes)}")
            for ex in d.examples[:1]:
                lines.append(f"- Example ({ex.title}): `{json.dumps(ex.component, separators=(',', ':'))}`")
            lines.append("")
        lines += [
            "Rules: use only the components listed above; use only the listed properties; "
            "always include 'id' and 'component'; never invent component names or properties.",
        ]
        return "\n".join(lines)

    def build(self) -> dict[str, Any]:
        s = self.settings
        official = official_catalog_document(s.protocol_version)
        include_functions = getattr(s, "include_functions", True)
        include_standard = getattr(s, "include_standard", True)
        defs = copy.deepcopy(official["$defs"]) if include_functions else {"anyFunction": {"not": {}}}
        # The union of all components is derived from the registry, not copied.
        defs["anyComponent"] = {
            "oneOf": [{"$ref": f"#/components/{n}"} for n in self.registry.names()],
            "discriminator": {"propertyName": "component"},
        }
        doc = {
            "$schema": official["$schema"],
            "$id": s.catalog_id,
            "protocolVersion": s.protocol_version,
            "title": s.catalog_title,
            "description": s.catalog_description,
            "catalogId": s.catalog_id,
            "instructions": self.instructions(),
            "components": {d.name: copy.deepcopy(d.schema_) for d in self.registry.list()},
            "functions": copy.deepcopy(official["functions"]),
            "$defs": defs,
            EXTENSION_KEY: {
                "catalog": {"slug": getattr(s, "slug", "default"), "owner": getattr(s, "owner", None)},
                "catalogVersion": s.catalog_version,
                "standardCatalogId": official["catalogId"],
                "components": {d.name: self._component_metadata(d) for d in self.registry.list()},
                "counts": {
                    "standard": len(self.registry.list(kind=ComponentKind.STANDARD)),
                    "custom": len(self.registry.list(kind=ComponentKind.CUSTOM)),
                },
            },
        }
        if not include_functions:
            del doc["functions"]
        if not include_standard:
            del doc[EXTENSION_KEY]["standardCatalogId"]
        return doc

    @staticmethod
    def _component_metadata(d) -> dict[str, Any]:
        """Non-protocol metadata for one component. Application fields appear only when set, so a generic
        component's entry is exactly what it always was."""
        meta: dict[str, Any] = {
            "kind": d.kind.value,
            "source": d.source.value,
            "category": d.category,
            "tags": d.tags,
            "version": d.version,
            "renderer": d.renderer.model_dump(),
            "examples": [e.model_dump() for e in d.examples],
        }
        if d.owner:
            meta["owner"] = d.owner
        if d.platform_owned:
            meta["platformOwned"] = True
        if d.deprecation:
            meta["deprecated"] = True
            meta["deprecation"] = d.deprecation.model_dump()
        if d.property_meta:
            meta["properties"] = {k: v.model_dump(exclude_defaults=True) for k, v in d.property_meta.items()}
        return meta
