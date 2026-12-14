"""Catalog endpoints, mounted twice from one definition.

* `/catalogs/{catalog}/...`  the explicit form: the catalog is named in the URL (`default`, `arka`, ...).
* `/catalog/...`            the original paths, kept for existing clients; they always address the catalog `default`.

Every catalog-scoped response carries `X-Catalog-Slug`, `X-Catalog-Id` and `X-Catalog-Version` headers. On the
explicit form the JSON bodies of list and validate responses also carry a `catalog` object; the legacy form's bodies
are exactly what they were before catalogs existed.
"""

from __future__ import annotations

from typing import Any

from a2ui.core import get_agent_to_renderer_schema_map, get_common_types_schema_map
from fastapi import APIRouter, Body, Depends, Query, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.errors import ApiError
from app.api.routes.deps import (  # noqa: F401  (re-exported: other modules import these names from here)
    HEADER_ID,
    HEADER_SHA256,
    HEADER_SLUG,
    check_validate_size,
    HEADER_VERSION,
    _404_CATALOG,
    _404_COMPONENT,
    _422,
    _err,
    _stamp,
    default_service,
    get_hub,
    ref_of,
    selected_service,
)
from app.api.routes.lifecycle import build_lifecycle_router
from app.api.routes.versions import build_versions_router
from app.catalog.definitions import DefinitionError
from app.catalog.hashing import sha256_of
from app.catalog.hub import CatalogHub
from app.catalog.models import (
    STATUS_CARD_EXAMPLE,
    ComponentCreate,
    ComponentDetail,
    ComponentKind,
    ComponentList,
    ComponentSource,
    ComponentSummary,
    ValidateRequest,
    ValidationResult,
)
from app.catalog.registry import DuplicateComponentError, UnknownComponentError
from app.catalog.service import CatalogService, ComponentVersionImmutableError, ProtectedComponentError
from app.catalog.store import StoreError

# Fields that exist only on the explicit form; the legacy form leaves them out so its bodies stay byte-identical.
_LEGACY_DETAIL_EXCLUDE = {"owner", "platform_owned", "property_meta", "deprecation"}
_LEGACY_LIST_EXCLUDE = {"catalog": True, "components": {"__all__": {"owner", "platform_owned", "deprecation"}}}
_LEGACY_VALIDATE_EXCLUDE = {"catalog"}


_VALIDATE_EXAMPLES = {
    "valid_component": {
        "summary": "A valid component (catalog `default`)",
        "value": {"component": {"id": "kpiRevenue", "component": "KpiCard", "label": "Revenue", "value": "$1.2M"}},
    },
    "invalid_component": {
        "summary": "Unsupported property (catalog `default`)",
        "value": {"component": {"id": "kpiRevenue", "component": "KpiCard", "label": "Revenue", "value": "$1.2M", "color": "red"}},
    },
    "surface_payload": {
        "summary": "A complete surface (createSurface + updateComponents), catalog `default`",
        "value": {"payload": [
            {"version": "1.0", "createSurface": {"surfaceId": "dash", "catalogId": "<catalogId from GET /catalogs/default>"}},
            {"version": "1.0", "updateComponents": {"surfaceId": "dash", "components": [
                {"id": "root", "component": "Column", "children": ["kpi"]},
                {"id": "kpi", "component": "KpiCard", "label": "Revenue", "value": "$1.2M"},
            ]}},
        ]},
    },
    "arka_surface": {
        "summary": "An ARKA surface with `@path` bindings (use with catalog `arka`)",
        "description": "Send to `POST /api/v1/catalogs/arka/validate`. Against `default` it is refused: that catalog's KpiCard is different.",
        "value": {"payload": [{"version": "1.0", "createSurface": {
            "surfaceId": "answer-1", "catalogId": "urn:arka:catalog:analytics:1.9.0", "sendDataModel": False,
            "components": [
                {"id": "root", "component": "Column", "children": ["kpi", "table"]},
                {"id": "kpi", "component": "KpiCard", "title": {"@path": "/kpi/title"}, "subtitle": {"@path": "/kpi/subtitle"},
                 "highlights": {"@path": "/kpi/highlights"}},
                {"id": "table", "component": "DataTable", "caption": {"@path": "/table/caption"},
                 "columns": {"@path": "/table/columns"}, "rows": {"@path": "/table/rows"}},
            ],
            "dataModel": {
                "kpi": {"title": "Revenue by business unit", "subtitle": "FY2025 · INR million",
                        "highlights": [{"label": "Highest", "value": "BU-02 · 2475.705"}]},
                "table": {"caption": "Revenue by business unit", "columns": [{"key": "member", "label": "Business unit", "align": "left"}],
                          "rows": [{"member": "BU-02"}]},
            },
        }}]},
    },
    "fragment": {
        "summary": "A fragment of an existing surface (partial=true)",
        "value": {"partial": True, "payload": {"version": "1.0", "updateComponents": {"surfaceId": "dash", "components": [
            {"id": "kpi", "component": "KpiCard", "label": "Revenue", "value": "$1.3M"}]}}},
    },
}

_CREATE_EXAMPLES = {
    "status_card": {"summary": "StatusCard (complete example)", "description": "Click Execute to register it, then GET /components/StatusCard.", "value": STATUS_CARD_EXAMPLE},
    "minimal": {
        "summary": "Minimal component",
        "value": {
            "name": "Badge", "description": "A small status label.",
            "schema": {"properties": {"text": {"$ref": "common_types.json#/$defs/DynamicString"}}, "required": ["text"]},
            "renderer": {"renderer_id": "custom.badge"},
        },
    },
}


class CatalogLinks(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    catalog: str
    components: str
    schema_: str = Field(alias="schema")
    instructions: str
    validate_: str = Field(alias="validate")


class CatalogSummary(BaseModel):
    slug: str = Field(description="URL name: use it as `{catalog}` in every path.", examples=["arka"])
    catalog_id: str = Field(description="The A2UI `catalogId` a surface names in `createSurface`.")
    title: str
    description: str
    version: str = Field(description="This catalog's own version (`x-catalogService.catalogVersion`).")
    protocol_version: str
    owner: str | None = Field(default=None, description="The application that owns the contract, if any.")
    component_count: int
    links: CatalogLinks


def build_router(*, scoped: bool) -> APIRouter:
    """The catalog routes. `scoped=True` reads the catalog from `{catalog}` in the path; `scoped=False` is the
    legacy form bound to the default catalog."""
    router = APIRouter()
    Service = Depends(selected_service if scoped else default_service)
    where = "the catalog named in the path" if scoped else "the default catalog (`default`; the explicit form is `/catalogs/default/...`)"
    detail_exclude = None if scoped else _LEGACY_DETAIL_EXCLUDE
    list_exclude = None if scoped else _LEGACY_LIST_EXCLUDE
    validate_exclude = None if scoped else _LEGACY_VALIDATE_EXCLUDE
    extra_404 = _404_CATALOG if scoped else {}

    @router.get(
        "",
        summary="Complete A2UI v1.0 catalog",
        description=(
            f"The generated catalog document of {where}, in the A2UI v1.0 catalog format: `catalogId`, `protocolVersion`, "
            "`instructions`, `components` and `$defs` (and `functions` when the catalog has them). Pass this to an A2UI-compatible "
            "agent or renderer. Registry metadata (category, tags, examples, renderer ids, platform ownership, property "
            "metadata) is under the non-protocol key `x-catalogService`, which never affects validation. Regenerated "
            "automatically when the registry changes."
        ),
        responses=extra_404,
    )
    def get_catalog(response: Response, svc: CatalogService = Service) -> dict[str, Any]:
        document = svc.document
        response.headers[HEADER_SHA256] = sha256_of(document)  # the hash of exactly this body; never part of it
        return document

    @router.get(
        "/components",
        response_model=ComponentList,
        response_model_exclude=list_exclude,
        summary="List and filter components",
        description=f"Summaries of every component registered in {where}. All filters are optional and combine with AND.",
        responses={**_422, **extra_404},
    )
    def list_components(
        kind: ComponentKind | None = Query(default=None, description="`standard` (official Basic Catalog) or `custom`."),
        source: ComponentSource | None = Query(default=None, description="`standard`, `developer` (source-controlled custom) or `api` (registered via POST, persisted)."),
        category: str | None = Query(default=None, description="Exact category, case-insensitive, e.g. `layout`, `charts`.", examples=["layout"]),
        tag: str | None = Query(default=None, description="Exact tag, case-insensitive.", examples=["dashboard"]),
        q: str | None = Query(default=None, description="Case-insensitive text search over name, description and tags."),
        svc: CatalogService = Service,
    ) -> ComponentList:
        items = svc.registry.list(kind=kind, source=source, category=category, tag=tag, q=q)
        return ComponentList(total=len(items), components=[ComponentSummary.of(d) for d in items], catalog=ref_of(svc))

    @router.get(
        "/components/{name}",
        response_model=ComponentDetail,
        response_model_by_alias=True,
        response_model_exclude=detail_exclude,
        summary="Component details",
        description=(
            f"Full definition of one component of {where}: properties, required/optional split, JSON Schema, examples, "
            "renderer metadata and (explicit form) application metadata. The same name can have a different definition in another catalog."
        ),
        responses={**extra_404, **_404_COMPONENT},
    )
    def get_component(name: str, svc: CatalogService = Service) -> ComponentDetail:
        try:
            return ComponentDetail.of(svc.registry.get(name))
        except UnknownComponentError:
            available = sorted(svc.registry.names())
            raise ApiError(404, "component_not_found", f"Unknown component '{name}'. Available: {', '.join(available)}", available) from None

    @router.get(
        "/schema",
        summary="Machine-readable schema bundle",
        description=(
            f"Everything needed to validate A2UI payloads offline against {where}: the generated `catalog`, the protocol's "
            "`commonTypes` and the `agentToRenderer` message schema. Use the `$ref`s inside the catalog "
            "(`common_types.json#/...`) against `commonTypes`."
        ),
        responses=extra_404,
    )
    def get_schema(svc: CatalogService = Service) -> dict[str, Any]:
        v = svc.config.protocol_version
        return {
            "protocolVersion": v,
            "catalog": svc.document,
            "commonTypes": get_common_types_schema_map(v),
            "agentToRenderer": get_agent_to_renderer_schema_map(v),
        }

    @router.get(
        "/instructions",
        response_class=PlainTextResponse,
        summary="LLM-friendly usage instructions",
        description=(
            f"Plain text (`text/plain`) for {where}: the catalog's guidance followed by generated per-component usage "
            "(required/optional properties, platform ownership, property notes and one example each). Intended to be dropped "
            "into a prompt by the consuming application; this service does not call any LLM."
        ),
        responses=extra_404,
    )
    def get_instructions(svc: CatalogService = Service) -> str:
        return svc.instructions()

    @router.post(
        "/validate",
        response_model=ValidationResult,
        response_model_exclude=validate_exclude,
        summary="Validate a component or A2UI payload",
        description=(
            f"Validates against {where}. Send exactly one of `component` or `payload`. Always returns **200** with `valid` and a "
            "list of structured `errors` (validation failures are results, not HTTP errors); **422** only for a malformed request.\n\n"
            "Each error has `code`, `message`, `path` and, where applicable, `component_id`, `surface_id`, `reference`. "
            "Unsupported properties are always rejected.\n\n"
            "A `payload` is treated as a complete description of every surface it touches (root present, all references "
            "resolve, nothing unreachable). A `createSurface.catalogId` must be this catalog's id. Set `partial: true` to "
            "validate a fragment of an existing surface."
        ),
        responses={**_422, **extra_404},
    )
    def validate(
        request: Request,
        body: ValidateRequest = Body(openapi_examples=_VALIDATE_EXAMPLES),
        svc: CatalogService = Service,
    ) -> ValidationResult:
        check_validate_size(request, body)
        v = svc.validator
        result = v.validate_component(body.component) if body.component is not None else v.validate_payload(body.payload, partial=body.partial)
        result.catalog = ref_of(svc)
        return result

    @router.post(
        "/components",
        status_code=201,
        response_model=ComponentDetail,
        response_model_by_alias=True,
        response_model_exclude=detail_exclude,
        summary="Register a custom component",
        description=(
            f"Registers a custom component in {where}, **persists it** to that catalog's own JSON store "
            "(`data/custom_components.json` for `default`, `data/custom_components.<catalog>.json` for the others) and makes it "
            "available immediately in that catalog's `GET /catalog`, `/components`, `/components/{name}`, `/schema`, "
            "`/instructions` and `/validate`. It is loaded again after a restart. Other catalogs are not affected, so the same "
            "name may be registered in each.\n\n"
            "`schema` lists only your properties (`properties`, `required`, `description`); the service adds the A2UI parts "
            "(`component`, `weight`). Use official types through `$ref` (e.g. `common_types.json#/$defs/DynamicString`). "
            "Examples are validated against the new catalog and must pass. Renderer metadata is descriptive only; no code is accepted or executed.\n\n"
            "Nothing is changed (registry or file) unless the request succeeds. Failures: **409** name already used in this catalog, "
            "**422** invalid definition (every problem listed), **500** the store could not be written."
        ),
        responses={
            **extra_404,
            **_err(409, "A component with this name already exists in this catalog (`component_exists`: standard, developer-defined or registered), "
                        "or this name and version were published before with different content (`component_version_immutable`).",
                   {"detail": "Component 'StatusCard' already exists (api); choose another name.", "code": "component_exists"}),
            **_err(422, "Malformed request body (`invalid_request`) or an unacceptable definition (`invalid_component_definition`, `detail` lists every problem).",
                   {"detail": ["schema.properties.id: 'id' is reserved by the protocol and cannot be declared.",
                               "examples['Healthy service']/status: StatusCard: 'fine' is not one of ['ok', 'warning', 'error', 'unknown']"],
                    "code": "invalid_component_definition"}),
            **_err(500, "The store could not be written; nothing was changed.",
                   {"detail": "The component store could not be written; nothing was changed.", "code": "persistence_error"}),
        },
    )
    def register_component(
        request: Request,
        response: Response,
        body: ComponentCreate = Body(openapi_examples=_CREATE_EXAMPLES),
        svc: CatalogService = Service,
    ) -> ComponentDetail:
        try:
            definition = svc.register_api_component(body)
        except DuplicateComponentError as exc:
            raise ApiError(409, "component_exists", str(exc)) from None
        except ComponentVersionImmutableError as exc:
            raise ApiError(409, "component_version_immutable", str(exc)) from None
        except DefinitionError as exc:
            raise ApiError(422, "invalid_component_definition", exc.problems) from None
        except StoreError:
            raise ApiError(500, "persistence_error", "The component store could not be written; nothing was changed.") from None
        response.headers["Location"] = f"{request.url.path.rstrip('/')}/{definition.name}"
        return ComponentDetail.of(definition)

    @router.delete(
        "/components/{name}",
        status_code=204,
        summary="Delete a registered custom component",
        description=(
            f"Deletes a component that was registered through `POST /components` in {where}, removes it from that catalog's JSON "
            "store and generated catalog immediately. **Standard and developer-defined components cannot be deleted** (403)."
        ),
        responses={
            **extra_404,
            **_err(403, "The component is standard or developer-defined (read-only through the API).",
                   {"detail": "Component 'Text' is a standard component and is read-only through the API.", "code": "component_read_only"}),
            **_404_COMPONENT,
            **_err(500, "The store could not be written; nothing was changed.",
                   {"detail": "The component store could not be written; nothing was changed.", "code": "persistence_error"}),
        },
    )
    def delete_component(name: str, svc: CatalogService = Service) -> Response:
        try:
            svc.delete_api_component(name)
        except UnknownComponentError:
            available = sorted(svc.registry.names())
            raise ApiError(404, "component_not_found", f"Unknown component '{name}'. Available: {', '.join(available)}", available) from None
        except ProtectedComponentError as exc:
            raise ApiError(403, "component_read_only", str(exc)) from None
        except StoreError:
            raise ApiError(500, "persistence_error", "The component store could not be written; nothing was changed.") from None
        return Response(status_code=204)

    if scoped:  # versioning and lifecycle exist on the explicit form only; the legacy paths keep their original surface
        router.include_router(build_versions_router())
        router.include_router(build_lifecycle_router())
    return router


# ---- the list of catalogs -------------------------------------------------------------------
index_router = APIRouter()


@index_router.get(
    "/catalogs",
    response_model=list[CatalogSummary],
    response_model_by_alias=True,
    summary="List the catalogs this service serves",
    description=(
        "Every catalog has its own `slug`, `catalogId`, version, components and custom-component store. Use the `slug` as "
        "`{catalog}` in `/catalogs/{catalog}/...`. The legacy `/catalog/...` paths address the catalog named `default`."
    ),
)
def list_catalogs(request: Request, hub: CatalogHub = Depends(get_hub)) -> list[CatalogSummary]:
    base = request.url.path.rstrip("/")
    out = []
    for slug, svc in hub.services():
        c = svc.config
        out.append(CatalogSummary(
            slug=slug, catalog_id=c.catalog_id, title=c.catalog_title, description=c.catalog_description, version=c.catalog_version,
            protocol_version=c.protocol_version, owner=c.owner, component_count=len(svc.registry.names()),
            links=CatalogLinks(catalog=f"{base}/{slug}", components=f"{base}/{slug}/components", schema_=f"{base}/{slug}/schema",
                               instructions=f"{base}/{slug}/instructions", validate_=f"{base}/{slug}/validate"),
        ))
    return out


scoped_router = build_router(scoped=True)
legacy_router = build_router(scoped=False)
