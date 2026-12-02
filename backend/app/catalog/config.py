"""Per-catalog configuration.

One service process serves several catalogs. Each has its own identity (`slug`, `catalog_id`, `catalog_version`),
its own component registry and its own custom-component store file, so the same component name can mean
different things in different catalogs. The attribute names `catalog_id`, `catalog_title`, `catalog_description`,
`catalog_version` and `protocol_version` match `app.core.config.Settings` on purpose: the builder and validator
read either object.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from app.core.config import DEFAULT_CATALOG, Settings

from .models import ComponentDefinition

SLUG_PATTERN = r"^[a-z][a-z0-9-]{0,31}$"
STORE_PREFIX = "custom_components"


@dataclass(frozen=True)
class CatalogConfig:
    slug: str
    catalog_id: str
    catalog_title: str
    catalog_description: str
    catalog_version: str
    protocol_version: str = "1.0"
    # Whether the official Basic Catalog components are registered in this catalog.
    include_standard: bool = True
    # Whether the document carries the official function set (`functions`, the common `$defs`). False = a catalog
    # with no functions: no `functions` key and `anyFunction` is `{"not": {}}`.
    include_functions: bool = True
    # LLM-facing text that opens GET .../instructions. None = the official Basic Catalog guidance.
    instructions_preamble: str | None = None
    owner: str | None = None  # the application that owns this catalog's contract (descriptive)
    developer_components: Callable[[], list[ComponentDefinition]] = field(default=lambda: [], repr=False)

    @property
    def store_filename(self) -> str:
        """The default catalog keeps its historical file name so existing stores keep working."""
        return f"{STORE_PREFIX}.json" if self.slug == DEFAULT_CATALOG else f"{STORE_PREFIX}.{self.slug}.json"


def default_config(settings: Settings) -> CatalogConfig:
    """The generic catalog, exactly as configured by the existing CATALOG_* settings."""
    from .custom import discover  # local import: custom/ imports models, not config

    return CatalogConfig(
        slug=DEFAULT_CATALOG,
        catalog_id=settings.catalog_id,
        catalog_title=settings.catalog_title,
        catalog_description=settings.catalog_description,
        catalog_version=settings.catalog_version,
        protocol_version=settings.protocol_version,
        developer_components=discover,
    )
