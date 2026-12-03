from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from app.api.errors import install_error_handlers
from app.api.routes import catalog, ops
from app.catalog.hub import CatalogHub
from app.catalog.service import CatalogService
from app.core.config import DEFAULT_CATALOG, Settings, settings as default_settings
from app.ops.context import build_context
from app.ops.logs import ensure_logging
from app.ops.middleware import OpsMiddleware
from app.ops.openapi import decorate

DESCRIPTION = """
REST API for **A2UI v1.0** component catalogs: the generated catalog JSON/schemas, LLM-friendly instructions, and payload
validation, for several independent catalogs served side by side.

* **Catalogs.** `GET /api/v1/catalogs` lists them. `default` is the generic catalog (official Basic Catalog components plus
  custom ones); `arka` is the ARKA analytics catalog (`urn:arka:catalog:analytics:1.5.0`, thirteen components). Each has its own id, version,
  components and custom-component store, so one component name can mean different things in different catalogs.
* **Selecting a catalog.** Every operation is `/api/v1/catalogs/{catalog}/...`. The original `/api/v1/catalog/...` paths remain
  and always address `default`. Responses carry `X-Catalog-Slug`, `X-Catalog-Id` and `X-Catalog-Version` headers.
* Base path: `/api/v1`. All responses are JSON except `.../instructions` (`text/plain`).
* Errors: every non-2xx body is `{"detail", "code"}`. Validation *failures* are normal 200 results.
* **Operations (SPR 2).** Optional API-key authentication with roles (`CATALOG_AUTH_MODE`: `disabled` (default) | `writes` | `all`;
  `Authorization: Bearer <key>` or `X-API-Key`): 401 `unauthenticated`, 403 `forbidden`. Every write attempt is appended to an audit
  log (`GET /api/v1/audit`, admin). `ETag`/`If-None-Match` (304) and `Cache-Control` on reads, `X-Request-ID` on every response,
  `GET /ready`, `GET /metrics` (Prometheus), request body limit (413) and an optional write rate limit (429). See docs/operations.md.
* Custom components registered through the API are persisted to a JSON file per catalog
  (`data/custom_components.json` for `default`, `data/custom_components.<catalog>.json` otherwise) and reloaded at startup
  (single service instance only). A catalog is rebuilt from its registry on every change.
* **Versions.** `POST /api/v1/catalogs/{catalog}/versions` freezes the live catalog as an immutable SemVer version with the sha256 of its
  document (canonical JSON, never stored inside it); `GET .../versions`, `.../versions/{version}` and the version-specific
  `components`, `schema`, `instructions` and `validate` routes serve and check against that snapshot. A version can be deprecated,
  never changed or deleted (`catalog_version_immutable`). Stored in `data/catalog_versions.<catalog>.json`.
* **Component lifecycle.** Custom components go `draft` -> `published` -> `deprecated`: `POST/GET/PUT/DELETE .../drafts`,
  `POST .../drafts/{name}/publish`, `POST .../components/{name}/deprecate`, `GET .../components/{name}/history` and
  `.../components/{name}/versions/{version}`. Published revisions are immutable (`component_version_immutable`). `POST .../components`
  still creates and publishes in one step.
* Register a component: `POST /api/v1/catalogs/{catalog}/components` (see its example). Delete one:
  `DELETE /api/v1/catalogs/{catalog}/components/{name}`. Standard (official) and developer-defined components are read-only.
"""

TAGS = [
    {"name": "catalogs", "description": "The catalogs served, and every operation on one catalog: `/catalogs/{catalog}/...`."},
    {"name": "catalog (legacy alias of `default`)", "description": "The original `/catalog/...` paths; identical operations on the catalog named `default`."},
    {"name": "meta", "description": "Health, readiness, metrics and the audit log."},
]


def create_app(settings: Settings | None = None, service: CatalogService | None = None, hub: CatalogHub | None = None) -> FastAPI:
    """`service` (kept for existing callers) serves as the `default` catalog alone; `hub` is a full set of catalogs; with
    neither, startup builds the default set (generic + ARKA)."""
    settings = settings or default_settings
    if hub is None and service is not None:
        hub = CatalogHub({DEFAULT_CATALOG: service})

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Loaded at startup, not import time. A corrupted store raises here and the service refuses to start.
        if hub is None:
            app.state.catalog_hub = CatalogHub.default_set(settings)
            app.state.catalog_service = app.state.catalog_hub.get(DEFAULT_CATALOG)
        yield

    app = FastAPI(title="A2UI Catalog Service", version=settings.catalog_version, description=DESCRIPTION,
                  openapi_tags=TAGS, lifespan=lifespan)
    if hub is not None:
        app.state.catalog_hub = hub
        app.state.catalog_service = hub.get(hub.default)
    ensure_logging()
    ctx = build_context(settings, lambda: getattr(app.state, "catalog_hub", None))  # raises AuthConfigError: fail closed
    app.state.ops = ctx
    install_error_handlers(app)
    app.add_middleware(OpsMiddleware, ctx=ctx)
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    if origins:  # added last = outermost, so preflights are answered before authentication
        app.add_middleware(
            CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST", "PUT", "DELETE"], allow_credentials=False,
            allow_headers=["Authorization", "X-API-Key", "Content-Type", "If-None-Match", "X-Request-ID"],
            expose_headers=["ETag", "X-Request-ID", "Retry-After", "X-Catalog-Slug", "X-Catalog-Id", "X-Catalog-Version", "X-Catalog-Sha256"],
        )
    app.include_router(catalog.index_router, prefix=settings.api_prefix, tags=["catalogs"])
    app.include_router(catalog.scoped_router, prefix=f"{settings.api_prefix}/catalogs/{{catalog}}", tags=["catalogs"])
    app.include_router(catalog.legacy_router, prefix=f"{settings.api_prefix}/catalog", tags=["catalog (legacy alias of `default`)"])

    app.include_router(ops.ops_router)
    app.include_router(ops.build_audit_router(settings.api_prefix))

    @app.get("/health", tags=["meta"], summary="Liveness check", responses={200: {"content": {"application/json": {"example": {"status": "ok"}}}}})
    def health() -> dict[str, str]:
        return {"status": "ok"}

    original_openapi = app.openapi

    def openapi() -> dict:
        if app.openapi_schema is None:
            decorate(original_openapi(), ctx.table)
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]
    return app


app = create_app()
