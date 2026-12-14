"""Catalogue versions: publish (freeze), list, retrieve, deprecate, and the version-specific read and validate routes.

Mounted under `/catalogs/{catalog}/versions` on the explicit (scoped) form only; the legacy `/catalog/...` paths have none.
Every route works for any catalogue the hub serves. The snapshot a version returns is exactly what was frozen: its
`sha256` is the hash of `document` (canonical JSON, see docs/versioning.md) and is never part of the document.
"""

from __future__ import annotations

from typing import Any

from a2ui.core import get_agent_to_renderer_schema_map, get_common_types_schema_map
from fastapi import APIRouter, Body, Depends, Query, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated

from app.api.errors import ApiError
from app.api.routes.deps import (
    HEADER_ID,
    HEADER_SHA256,
    HEADER_VERSION,
    _404_CATALOG,
    _422,
    _err,
    check_validate_size,
    selected_service,
)
from app.catalog.models import (
    CatalogRef,
    ComponentDetail,
    ComponentKind,
    ComponentList,
    ComponentSource,
    ComponentSummary,
    ValidateRequest,
    ValidationResult,
)
from app.catalog.registry import UnknownComponentError
from app.catalog.semver import SEMVER_PATTERN
from app.catalog.service import CatalogService
from app.catalog.store import StoreError
from app.catalog.versions import (
    CatalogVersionConflictError,
    CatalogVersionRecord,
    FrozenCatalog,
    UnknownCatalogVersionError,
    VersionAlreadyDeprecatedError,
    VersionDeprecation,
)

_PERSISTENCE = _err(500, "The version store could not be written; nothing was changed.",
                    {"detail": "The catalogue version store could not be written; nothing was changed.", "code": "persistence_error"})
_404_VERSION = _err(404, "No published version with that number in this catalog (`code: catalog_version_not_found`, `available` lists them).",
                    {"detail": "Unknown catalogue version '9.9.9'. Published: 1.3.0", "code": "catalog_version_not_found", "available": ["1.3.0"]})


class PublishVersionRequest(BaseModel):
    """Both fields are optional; an empty body (or none) publishes the live catalogue under its own `catalogVersion`."""

    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{}, {"version": "1.4.0", "notes": "Adds DataTable pagination."}]})

    version: str | None = Field(
        default=None, pattern=SEMVER_PATTERN, examples=["1.3.0"],
        description="SemVer 2.0.0 (`x.y.z`, optional `-prerelease` and `+build`). Default: the live catalogue's `catalogVersion`. "
                    "The frozen document carries this number as its `x-catalogService.catalogVersion`; its `catalogId` does not change.",
    )
    notes: Annotated[str, StringConstraints(max_length=2000)] | None = Field(default=None, description="Free text kept with the version (release notes).")


class DeprecateVersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000, examples=["Superseded by 1.4.0."], description="Why the version is deprecated.")


class CatalogIdentity(BaseModel):
    slug: str
    catalog_id: str


class VersionSummary(BaseModel):
    version: str
    status: str = Field(description="`published` or `deprecated`. A deprecated version stays retrievable and valid.")
    sha256: str = Field(description="sha256 (lowercase hex) of the canonical JSON of the whole snapshot document.")
    published_at: str = Field(description="UTC publication time, ISO 8601 with `Z`.")
    protocol_version: str
    component_count: int
    notes: str | None = None


class VersionList(BaseModel):
    catalog: CatalogIdentity
    latest: str | None = Field(description="Highest SemVer among versions that are not deprecated; null when there is none.")
    versions: list[VersionSummary] = Field(description="Ordered by SemVer ascending.")


class VersionDetail(BaseModel):
    version: str
    status: str
    sha256: str
    published_at: str
    protocol_version: str
    catalog_id: str
    notes: str | None = None
    deprecation: VersionDeprecation | None = Field(default=None, description="Present once the version is deprecated; kept outside `document`, so the hash is unchanged.")
    document: dict[str, Any] = Field(description="The frozen catalogue document, exactly as it was served and hashed.")


def _summary(record: CatalogVersionRecord) -> VersionSummary:
    return VersionSummary(
        version=record.version, status=record.status, sha256=record.sha256, published_at=record.published_at,
        protocol_version=record.protocol_version, component_count=len(record.document.get("components", {})), notes=record.notes,
    )


def _detail(record: CatalogVersionRecord) -> VersionDetail:
    return VersionDetail(
        version=record.version, status=record.status, sha256=record.sha256, published_at=record.published_at,
        protocol_version=record.protocol_version, catalog_id=record.catalog_id, notes=record.notes,
        deprecation=record.deprecation, document=record.document,
    )


def _stamp_version(response: Response, record: CatalogVersionRecord) -> None:
    """The snapshot's identity replaces the live catalogue's version header set by the catalog dependency."""
    response.headers[HEADER_ID] = record.catalog_id
    response.headers[HEADER_VERSION] = record.version
    response.headers[HEADER_SHA256] = record.sha256


def _frozen(svc: CatalogService, version: str) -> FrozenCatalog:
    try:
        return svc.versions.frozen(version)
    except UnknownCatalogVersionError:
        published = [r.version for r in svc.versions.records()]
        raise ApiError(404, "catalog_version_not_found", f"Unknown catalogue version '{version}'. Published: {', '.join(published) or 'none'}", published) from None


def build_versions_router() -> APIRouter:
    router = APIRouter()
    Service = Depends(selected_service)

    @router.post(
        "/versions",
        response_model=VersionDetail,
        status_code=201,
        summary="Publish (freeze) the current catalogue as an immutable version",
        description=(
            "Freezes the live catalogue document, its instructions and the component definitions behind it under a SemVer, "
            "with the sha256 of the whole document. Published versions are immutable and append-only.\n\n"
            "* New version: **201** with the version record.\n"
            "* The same version is already published with the same hash: **200**, the existing record (idempotent).\n"
            "* The same version is published with a different hash (the catalogue changed since): **409 `catalog_version_immutable`**; "
            "the body states both hashes. Publish the change under a new version.\n"
            "* Invalid SemVer in `version`: **422 `invalid_request`**; **422 `invalid_catalog_version`** when no `version` is given and the catalogue's own configured version is not SemVer. "
            "Store write failure: **500** (nothing changed).\n\n"
            "The hash is computed over the document as served, with `x-catalogService.catalogVersion` set to the published "
            "version, using compact JSON with keys sorted at every level (`json.dumps(doc, sort_keys=True, separators=(',', ':'), "
            "ensure_ascii=False)`), UTF-8. It is never stored inside the document."
        ),
        responses={
            **_404_CATALOG,
            200: {"model": VersionDetail, "description": "This version was already published with identical content; the existing record is returned."},
            **_err(409, "The version exists with different content (`code: catalog_version_immutable`).",
                   {"detail": "Catalogue version 1.3.0 is already published with sha256 aaaa...; the current catalogue hashes to bbbb.... A published version is immutable: publish the changes under a new version.",
                    "code": "catalog_version_immutable", "existing_sha256": "a" * 64, "offered_sha256": "b" * 64}),
            **_422,
            **_PERSISTENCE,
        },
    )
    def publish_version(
        response: Response,
        body: PublishVersionRequest | None = Body(default=None),
        svc: CatalogService = Service,
    ) -> VersionDetail:
        request = body or PublishVersionRequest()
        try:
            record, created = svc.publish_version(request.version, request.notes)
        except CatalogVersionConflictError as exc:
            raise ApiError(409, "catalog_version_immutable", str(exc), extra={"existing_sha256": exc.existing, "offered_sha256": exc.offered}) from None
        except ValueError as exc:
            raise ApiError(422, "invalid_catalog_version", str(exc)) from None
        except StoreError:
            raise ApiError(500, "persistence_error", "The catalogue version store could not be written; nothing was changed.") from None
        if not created:
            response.status_code = 200
        _stamp_version(response, record)
        return _detail(record)

    @router.get(
        "/versions",
        response_model=VersionList,
        summary="List published catalogue versions",
        description="Every published version of this catalogue, ordered by SemVer ascending, and `latest` (the highest version that is not deprecated).",
        responses=_404_CATALOG,
    )
    def list_versions(svc: CatalogService = Service) -> VersionList:
        return VersionList(
            catalog=CatalogIdentity(slug=svc.config.slug, catalog_id=svc.config.catalog_id),
            latest=svc.versions.latest(),
            versions=[_summary(r) for r in svc.versions.records()],
        )

    @router.get(
        "/versions/{version}",
        response_model=VersionDetail,
        summary="One published version with its frozen document",
        description="The frozen catalogue document and its metadata. Headers `X-Catalog-Id`, `X-Catalog-Version` and `X-Catalog-Sha256` identify the snapshot. A deprecated version is still returned.",
        responses={**_404_CATALOG, **_404_VERSION},
    )
    def get_version(version: str, response: Response, svc: CatalogService = Service) -> VersionDetail:
        record = _frozen(svc, version).record
        _stamp_version(response, record)
        return _detail(record)

    @router.get(
        "/versions/{version}/components",
        response_model=ComponentList,
        summary="List the components of a published version",
        description="Same shape and filters as the live `/components`, served from the frozen snapshot.",
        responses={**_404_CATALOG, **_404_VERSION, **_422},
    )
    def list_version_components(
        version: str,
        response: Response,
        kind: ComponentKind | None = Query(default=None, description="`standard` or `custom`."),
        source: ComponentSource | None = Query(default=None, description="`standard`, `developer` or `api`."),
        category: str | None = Query(default=None, description="Exact category, case-insensitive."),
        tag: str | None = Query(default=None, description="Exact tag, case-insensitive."),
        q: str | None = Query(default=None, description="Case-insensitive text search over name, description and tags."),
        svc: CatalogService = Service,
    ) -> ComponentList:
        frozen = _frozen(svc, version)
        _stamp_version(response, frozen.record)
        items = frozen.registry.list(kind=kind, source=source, category=category, tag=tag, q=q)
        ref = CatalogRef(slug=svc.config.slug, catalog_id=frozen.record.catalog_id, version=frozen.record.version)
        return ComponentList(total=len(items), components=[ComponentSummary.of(d) for d in items], catalog=ref)

    @router.get(
        "/versions/{version}/components/{name}",
        response_model=ComponentDetail,
        response_model_by_alias=True,
        summary="Component details in a published version",
        description="Same shape as the live `/components/{name}`, served from the frozen snapshot.",
        responses={**_404_CATALOG, **_404_VERSION,
                   **_err(404, "No such version, or no component with that name in that version (`catalog_version_not_found`, `component_not_found`).",
                          {"detail": "Unknown component 'Nope'. Available: ...", "code": "component_not_found"})},
    )
    def get_version_component(version: str, name: str, response: Response, svc: CatalogService = Service) -> ComponentDetail:
        frozen = _frozen(svc, version)
        _stamp_version(response, frozen.record)
        try:
            return ComponentDetail.of(frozen.registry.get(name))
        except UnknownComponentError:
            available = sorted(frozen.registry.names())
            raise ApiError(404, "component_not_found", f"Unknown component '{name}' in version {version}. Available: {', '.join(available)}", available) from None

    @router.get(
        "/versions/{version}/schema",
        summary="Schema bundle of a published version",
        description="Same bundle as the live `/schema` (`catalog`, `commonTypes`, `agentToRenderer`), with `catalog` being the frozen document.",
        responses={**_404_CATALOG, **_404_VERSION},
    )
    def get_version_schema(version: str, response: Response, svc: CatalogService = Service) -> dict[str, Any]:
        record = _frozen(svc, version).record
        _stamp_version(response, record)
        v = record.protocol_version
        return {
            "protocolVersion": v,
            "catalog": record.document,
            "commonTypes": get_common_types_schema_map(v),
            "agentToRenderer": get_agent_to_renderer_schema_map(v),
        }

    @router.get(
        "/versions/{version}/instructions",
        response_class=PlainTextResponse,
        summary="LLM instructions of a published version",
        description="`text/plain`: the instructions frozen with the version (identical to `document.instructions`). This service does not call any LLM.",
        responses={**_404_CATALOG, **_404_VERSION},
    )
    def get_version_instructions(version: str, response: Response, svc: CatalogService = Service) -> str:
        record = _frozen(svc, version).record
        _stamp_version(response, record)
        return record.document["instructions"]

    @router.post(
        "/versions/{version}/validate",
        response_model=ValidationResult,
        summary="Validate a component or payload against a published version",
        description=(
            "Same body, rules and result as the live `/validate`, but against the frozen snapshot. A deprecated version still validates. "
            "Always **200** with `valid` and `errors`; **422** only for a malformed request."
        ),
        responses={**_404_CATALOG, **_404_VERSION, **_422},
    )
    def validate_version(version: str, request: Request, response: Response, body: ValidateRequest = Body(), svc: CatalogService = Service) -> ValidationResult:
        check_validate_size(request, body)
        frozen = _frozen(svc, version)
        _stamp_version(response, frozen.record)
        v = frozen.validator
        result = v.validate_component(body.component) if body.component is not None else v.validate_payload(body.payload, partial=body.partial)
        result.catalog = CatalogRef(slug=svc.config.slug, catalog_id=frozen.record.catalog_id, version=frozen.record.version)
        return result

    @router.post(
        "/versions/{version}/deprecate",
        response_model=VersionDetail,
        summary="Deprecate a published version",
        description=(
            "Marks the version `deprecated` with a reason. Its snapshot and `sha256` do not change and it stays retrievable and valid; "
            "it no longer counts as `latest`. **404** unknown version; **409 `catalog_version_already_deprecated`**."
        ),
        responses={**_404_CATALOG, **_404_VERSION,
                   **_err(409, "The version is already deprecated.", {"detail": "Catalogue version 1.3.0 is already deprecated.", "code": "catalog_version_already_deprecated"}),
                   **_422, **_PERSISTENCE},
    )
    def deprecate_version(version: str, response: Response, body: DeprecateVersionRequest = Body(), svc: CatalogService = Service) -> VersionDetail:
        try:
            record = svc.versions.deprecate(version, body.reason)
        except UnknownCatalogVersionError:
            _frozen(svc, version)  # raises the 404 with the list of published versions
            raise
        except VersionAlreadyDeprecatedError:
            raise ApiError(409, "catalog_version_already_deprecated", f"Catalogue version {version} is already deprecated.") from None
        except StoreError:
            raise ApiError(500, "persistence_error", "The catalogue version store could not be written; nothing was changed.") from None
        _stamp_version(response, record)
        return _detail(record)

    return router
