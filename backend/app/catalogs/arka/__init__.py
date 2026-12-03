"""The ARKA analytics catalog: `urn:arka:catalog:analytics:1.5.0`.

The thirteen component schemas are ARKA's contract, copied UNMODIFIED into `contract/` (never retyped or redesigned
here). This module only wraps each schema in a `ComponentDefinition` with application metadata from `metadata.py`.
To take a new contract release, replace the JSON file and the version constants below; the tests compare the served
catalog with the file.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

from app.catalog.config import CatalogConfig
from app.catalog.models import ComponentDefinition, ComponentKind, ComponentSource, RendererInfo

from . import metadata

SLUG = "arka"
CONTRACT_PATH = Path(__file__).parent / "contract" / "a2ui-analytics-catalog.v1.json"


@cache
def contract() -> dict[str, Any]:
    """ARKA's catalogue document exactly as supplied. Treat as read-only."""
    return json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


def definitions() -> list[ComponentDefinition]:
    """One definition per component in the contract, in the contract's order. Fails if the contract and the
    metadata disagree about which components exist, so a new contract cannot ship without its metadata."""
    components = contract()["components"]
    if set(components) != set(metadata.METADATA):
        raise RuntimeError(
            f"ARKA contract components {sorted(components)} and metadata {sorted(metadata.METADATA)} must match."
        )
    out = []
    for name, schema in components.items():
        meta = metadata.METADATA[name]
        out.append(ComponentDefinition(
            name=name,
            description=meta["description"],
            schema=json.loads(json.dumps(schema)),  # a private copy: the cached contract is never mutated
            category=meta["category"],
            tags=meta["tags"],
            examples=meta["examples"],
            version=metadata.COMPONENT_VERSION,
            kind=ComponentKind.CUSTOM,
            source=ComponentSource.DEVELOPER,
            renderer=RendererInfo(renderer_id=f"arka.analytics.{name}", frameworks=["react"]),
            owner=metadata.OWNER,
            platform_owned=meta.get("platform_owned", False),
            property_meta=meta["properties"],
        ))
    return out


def config() -> CatalogConfig:
    doc = contract()
    return CatalogConfig(
        slug=SLUG,
        catalog_id=doc["catalogId"],
        catalog_title="ARKA Analytics Catalog",
        catalog_description="The ARKA analytics components for A2UI v1.0, served exactly as ARKA's catalogue contract defines them.",
        catalog_version=doc["catalogId"].rsplit(":", 1)[1],
        protocol_version=doc["protocolVersion"],
        include_standard=False,
        include_functions=False,
        instructions_preamble=metadata.INSTRUCTIONS_PREAMBLE,
        owner=metadata.OWNER,
        developer_components=definitions,
    )
