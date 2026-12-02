"""Standard components: read straight from the official A2UI v1.0 Basic Catalog
shipped in the `a2ui-core` package. Nothing is copied or edited, so the schemas stay
protocol-exact. Only presentation metadata (category, tags, examples) lives here."""

from __future__ import annotations

from typing import Any

from a2ui.core.basic_catalog import BasicCatalog

from app.catalog.models import ComponentDefinition, ComponentKind, RendererInfo

from .metadata import METADATA


def official_catalog_document(protocol_version: str = "1.0") -> dict[str, Any]:
    return BasicCatalog(protocol_version).to_json()


def _description(schema: dict[str, Any], name: str) -> str:
    for part in [schema, *schema.get("allOf", [])]:
        if part.get("description"):
            return part["description"]
    return f"Official A2UI Basic Catalog '{name}' component."


def definitions(protocol_version: str = "1.0") -> list[ComponentDefinition]:
    doc = official_catalog_document(protocol_version)
    out = []
    for name, schema in doc["components"].items():
        meta = METADATA.get(name, {})
        out.append(
            ComponentDefinition(
                name=name,
                description=_description(schema, name),
                schema=schema,
                category=meta.get("category", "other"),
                tags=meta.get("tags", []),
                examples=meta.get("examples", []),
                version=protocol_version,
                kind=ComponentKind.STANDARD,
                renderer=RendererInfo(renderer_id=f"a2ui.basic.{name}"),
            )
        )
    return out
