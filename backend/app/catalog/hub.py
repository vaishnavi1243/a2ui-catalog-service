"""The set of catalogs this service serves, addressed by slug.

Each catalog is an independent `CatalogService` (own registry, own validator, own store file), so a component name is
unique only WITHIN a catalog: `KpiCard` in `default` and `KpiCard` in `arka` are different definitions that never
see each other.
"""

from __future__ import annotations

from app.catalogs import arka
from app.core.config import DEFAULT_CATALOG, Settings

from .service import CatalogService


class UnknownCatalogError(KeyError):
    pass


class CatalogHub:
    def __init__(self, services: dict[str, CatalogService], default: str = DEFAULT_CATALOG) -> None:
        if default not in services:
            raise ValueError(f"the default catalog {default!r} must be one of {sorted(services)}")
        ids = [s.config.catalog_id for s in services.values()]
        if len(set(ids)) != len(ids):
            raise ValueError("every catalog needs its own catalogId")
        self._services = dict(services)
        self.default = default

    @classmethod
    def default_set(cls, settings: Settings) -> CatalogHub:
        """The catalogs named in `settings.enabled_catalogs` (default: the generic catalog plus the ARKA catalog), each with
        its own store file under `settings.data_dir`. Naming an unknown catalog is a startup error, never ignored."""
        slugs = [part.strip() for part in settings.enabled_catalogs.split(",") if part.strip()]
        unknown = sorted(set(slugs) - {DEFAULT_CATALOG, arka.SLUG})
        if unknown:
            raise ValueError(f"CATALOG_ENABLED_CATALOGS names unknown catalogs {unknown}; available: {[DEFAULT_CATALOG, arka.SLUG]}")
        services = {DEFAULT_CATALOG: CatalogService.default(settings)}
        if arka.SLUG in slugs:
            services[arka.SLUG] = CatalogService.for_config(arka.config(), settings.data_dir)
        return cls(services)

    def get(self, slug: str) -> CatalogService:
        try:
            return self._services[slug]
        except KeyError:
            raise UnknownCatalogError(slug) from None

    def slugs(self) -> list[str]:
        return list(self._services)

    def services(self) -> list[tuple[str, CatalogService]]:
        return list(self._services.items())
