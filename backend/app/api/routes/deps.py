"""Shared route dependencies and OpenAPI error helpers (used by the catalog and the versioning/lifecycle routers)."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, Path, Request, Response

from app.api.errors import ApiError, ErrorResponse
from app.catalog.hub import CatalogHub, UnknownCatalogError
from app.catalog.models import CatalogRef
from app.catalog.service import CatalogService

HEADER_SLUG, HEADER_ID, HEADER_VERSION = "X-Catalog-Slug", "X-Catalog-Id", "X-Catalog-Version"

def ref_of(svc: CatalogService) -> CatalogRef:
    return CatalogRef(slug=svc.config.slug, catalog_id=svc.config.catalog_id, version=svc.config.catalog_version)


def _stamp(response: Response, svc: CatalogService) -> CatalogService:
    response.headers[HEADER_SLUG] = svc.config.slug
    response.headers[HEADER_ID] = svc.config.catalog_id
    response.headers[HEADER_VERSION] = svc.config.catalog_version
    return svc


def check_validate_size(request: Request, body: Any) -> None:
    """Refuse a validate request that carries more components than `CATALOG_MAX_VALIDATE_COMPONENTS`. Validation costs
    about 2 ms per component, so an unbounded count would let one request hold a worker for as long as the body limit allows."""
    limit = request.app.state.ops.settings.max_validate_components
    if body.component is not None:
        return
    messages = body.payload if isinstance(body.payload, list) else [body.payload]
    count = 0
    for message in messages:
        update = message.get("updateComponents") if isinstance(message, dict) else None
        components = update.get("components") if isinstance(update, dict) else None
        if isinstance(components, list):
            count += len(components)
    if count > limit:
        raise ApiError(
            422, "payload_too_large",
            f"The request carries {count} components; this service validates at most {limit} per request "
            "(CATALOG_MAX_VALIDATE_COMPONENTS). Split the surface into parts and validate them with partial=true.",
        )


def get_hub(request: Request) -> CatalogHub:
    return request.app.state.catalog_hub


def selected_service(
    response: Response,
    catalog: str = Path(
        description="Which catalog to operate on. List them with `GET /api/v1/catalogs`.", examples=["default", "arka"]
    ),
    hub: CatalogHub = Depends(get_hub),
) -> CatalogService:
    try:
        return _stamp(response, hub.get(catalog))
    except UnknownCatalogError:
        available = hub.slugs()
        raise ApiError(404, "catalog_not_found", f"Unknown catalog '{catalog}'. Available: {', '.join(available)}", available) from None


def default_service(response: Response, hub: CatalogHub = Depends(get_hub)) -> CatalogService:
    return _stamp(response, hub.get(hub.default))


def _err(status: int, description: str, example: Any) -> dict[int, dict[str, Any]]:
    return {status: {"model": ErrorResponse, "description": description, "content": {"application/json": {"example": example}}}}


_422 = {422: {"model": ErrorResponse, "description": "Malformed request (e.g. invalid query parameter or body shape)."}}
_404_CATALOG = _err(404, "No catalog with that name (`code: catalog_not_found`, `available` lists the valid ones).",
                    {"detail": "Unknown catalog 'nope'. Available: default, arka", "code": "catalog_not_found", "available": ["default", "arka"]})
_404_COMPONENT = _err(404, "No component with that name in this catalog (`code: component_not_found`).",
                      {"detail": "Unknown component 'Nope'. Available: ...", "code": "component_not_found"})

HEADER_SHA256 = "X-Catalog-Sha256"
