"""Custom component lifecycle: drafts, publish, deprecate, history and revisions.

States: `draft` -> `published` -> `deprecated`. Only API-managed components take part; standard and developer components
are read-only (403 `component_read_only`). Drafts are stored but are not part of the catalogue: they never appear in
`/components`, `/schema`, `/instructions` or `/validate`. Published revisions are immutable.
Mounted on the explicit (scoped) form only.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Request, Response

from app.api.errors import ApiError
from app.api.routes.deps import _404_CATALOG, _404_COMPONENT, _422, _err, selected_service
from app.catalog.definitions import DefinitionError
from app.catalog.models import (
    STATUS_CARD_EXAMPLE,
    ComponentCreate,
    ComponentDetail,
    ComponentHistory,
    ComponentRevision,
    ComponentRevisionDetail,
    DeprecateComponentRequest,
    DraftList,
    DraftRecord,
)
from app.catalog.registry import DuplicateComponentError, UnknownComponentError
from app.catalog.service import (
    CatalogService,
    ComponentAlreadyDeprecatedError,
    ComponentVersionImmutableError,
    ComponentVersionNotHigherError,
    DraftExistsError,
    DraftNameMismatchError,
    InvalidReplacementError,
    ProtectedComponentError,
    UnknownDraftError,
    UnknownRevisionError,
)
from app.catalog.store import StoreError

_PERSISTENCE = _err(500, "The component store could not be written; nothing was changed.",
                    {"detail": "The component store could not be written; nothing was changed.", "code": "persistence_error"})
_404_DRAFT = _err(404, "No draft with that name (`code: draft_not_found`).",
                  {"detail": "No draft of 'StatusCard'. Drafts: none", "code": "draft_not_found"})
_403_READ_ONLY = _err(403, "The component is standard or developer-defined (read-only through the API).",
                      {"detail": "Component 'Text' is a standard component and is read-only through the API.", "code": "component_read_only"})
_422_DEFINITION = _err(422, "Malformed body (`invalid_request`) or an unacceptable definition (`invalid_component_definition`, `detail` lists every problem).",
                       {"detail": ["schema.properties.id: 'id' is reserved by the protocol and cannot be declared."], "code": "invalid_component_definition"})
_DRAFT_EXAMPLES = {"status_card": {"summary": "StatusCard", "value": STATUS_CARD_EXAMPLE}}


def _available(svc: CatalogService) -> list[str]:
    return sorted(svc.registry.names())


def _raise_draft_errors(exc: Exception, name: str, svc: CatalogService) -> None:
    """Map the service's exceptions to the documented HTTP errors. Always raises."""
    if isinstance(exc, DuplicateComponentError):
        raise ApiError(409, "component_exists", str(exc)) from None
    if isinstance(exc, ComponentVersionNotHigherError):
        raise ApiError(409, "component_version_not_higher", str(exc)) from None
    if isinstance(exc, ComponentVersionImmutableError):
        raise ApiError(409, "component_version_immutable", str(exc)) from None
    if isinstance(exc, DraftExistsError):
        raise ApiError(409, "draft_exists", str(exc)) from None
    if isinstance(exc, DefinitionError):
        raise ApiError(422, "invalid_component_definition", exc.problems) from None
    if isinstance(exc, DraftNameMismatchError):
        raise ApiError(422, "draft_name_mismatch", str(exc)) from None
    if isinstance(exc, UnknownDraftError):
        drafts = [d.name for d in svc.list_drafts()]
        raise ApiError(404, "draft_not_found", f"No draft of '{name}'. Drafts: {', '.join(drafts) or 'none'}", drafts) from None
    if isinstance(exc, StoreError):
        raise ApiError(500, "persistence_error", "The component store could not be written; nothing was changed.") from None
    raise exc


def build_lifecycle_router() -> APIRouter:
    router = APIRouter()
    Service = Depends(selected_service)

    @router.post(
        "/drafts",
        response_model=DraftRecord,
        response_model_by_alias=True,
        status_code=201,
        summary="Create a component draft",
        description=(
            "Stores a definition (same body as `POST /components`) **without publishing it**. A draft is not in the catalogue, "
            "`/components`, `/schema`, `/instructions` or `/validate`. The definition is checked structurally now and in full when "
            "published. One draft per component name. The name may equal a published API component only if `version` is higher than "
            "the published one (a new version); it can never equal a standard or developer component."
        ),
        responses={**_404_CATALOG,
                   **_err(409, "`draft_exists`, `component_exists` (standard, developer or a name the catalog cannot take) or `component_version_not_higher`.",
                          {"detail": "A draft of 'StatusCard' already exists; replace it with PUT or delete it first.", "code": "draft_exists"}),
                   **_422_DEFINITION, **_PERSISTENCE},
    )
    def create_draft(request: Request, response: Response, body: ComponentCreate = Body(openapi_examples=_DRAFT_EXAMPLES), svc: CatalogService = Service) -> DraftRecord:
        try:
            draft = svc.create_draft(body)
        except Exception as exc:  # noqa: BLE001  mapped (or re-raised) below
            _raise_draft_errors(exc, body.name, svc)
        response.headers["Location"] = f"{request.url.path.rstrip('/')}/{draft.name}"
        return draft

    @router.get(
        "/drafts",
        response_model=DraftList,
        response_model_by_alias=True,
        summary="List drafts",
        description="Every stored draft of this catalog, ordered by name.",
        responses=_404_CATALOG,
    )
    def list_drafts(svc: CatalogService = Service) -> DraftList:
        drafts = svc.list_drafts()
        return DraftList(total=len(drafts), drafts=drafts)

    @router.get(
        "/drafts/{name}",
        response_model=DraftRecord,
        response_model_by_alias=True,
        summary="Get a draft",
        description="The stored draft: its definition as submitted, `created_at` and `updated_at`. **404 `draft_not_found`** when there is none.",
        responses={**_404_CATALOG, **_404_DRAFT},
    )
    def get_draft(name: str, svc: CatalogService = Service) -> DraftRecord:
        try:
            return svc.get_draft(name)
        except UnknownDraftError as exc:
            _raise_draft_errors(exc, name, svc)
            raise

    @router.put(
        "/drafts/{name}",
        response_model=DraftRecord,
        response_model_by_alias=True,
        summary="Replace a draft",
        description="Replaces the draft's whole definition. The body's `name` must equal the path. Published revisions and the live catalogue are never touched.",
        responses={**_404_CATALOG, **_404_DRAFT,
                   **_err(409, "`component_exists` or `component_version_not_higher`.", {"detail": "Component 'StatusCard' is published at 1.0.0; a new version must be higher than that, got 1.0.0.", "code": "component_version_not_higher"}),
                   **_err(422, "Malformed body, `draft_name_mismatch` or `invalid_component_definition`.", {"detail": "The body names 'Other' but the draft is 'StatusCard'.", "code": "draft_name_mismatch"}),
                   **_PERSISTENCE},
    )
    def replace_draft(name: str, body: ComponentCreate = Body(openapi_examples=_DRAFT_EXAMPLES), svc: CatalogService = Service) -> DraftRecord:
        try:
            return svc.replace_draft(name, body)
        except Exception as exc:  # noqa: BLE001
            _raise_draft_errors(exc, name, svc)
            raise

    @router.delete(
        "/drafts/{name}",
        status_code=204,
        summary="Delete a draft",
        description="Removes the draft only. A published component of the same name is not affected.",
        responses={**_404_CATALOG, **_404_DRAFT, **_PERSISTENCE},
    )
    def delete_draft(name: str, svc: CatalogService = Service) -> Response:
        try:
            svc.delete_draft(name)
        except Exception as exc:  # noqa: BLE001
            _raise_draft_errors(exc, name, svc)
            raise
        return Response(status_code=204)

    @router.post(
        "/drafts/{name}/publish",
        response_model=ComponentDetail,
        response_model_by_alias=True,
        status_code=201,
        summary="Publish a draft",
        description=(
            "Validates the draft exactly as `POST /components` does (including that every example passes), appends an immutable revision "
            "to the component's history and makes it live at once; the draft is consumed. **201** with the component.\n\n"
            "If the live component already has this version and identical content: **200**, nothing changes (idempotent). "
            "Same name and version with different content than any earlier revision: **409 `component_version_immutable`**. "
            "A version lower than the live one: **409 `component_version_not_higher`**."
        ),
        responses={**_404_CATALOG, **_404_DRAFT,
                   200: {"model": ComponentDetail, "description": "The live component already has this version with identical content."},
                   **_err(409, "`component_version_immutable`, `component_version_not_higher` or `component_exists`.",
                          {"detail": "Component 'StatusCard' version 1.0.0 was already published with different content. A published revision is immutable: publish the change under a higher version.", "code": "component_version_immutable"}),
                   **_422_DEFINITION, **_PERSISTENCE},
    )
    def publish_draft(name: str, request: Request, response: Response, svc: CatalogService = Service) -> ComponentDetail:
        try:
            definition, created = svc.publish_draft(name)
        except Exception as exc:  # noqa: BLE001
            _raise_draft_errors(exc, name, svc)
            raise
        if not created:
            response.status_code = 200
        response.headers["Location"] = f"{request.url.path.rsplit('/drafts/', 1)[0]}/components/{definition.name}"
        return ComponentDetail.of(definition)

    @router.post(
        "/components/{name}/deprecate",
        response_model=ComponentDetail,
        response_model_by_alias=True,
        summary="Deprecate an API-managed component",
        description=(
            "Marks the live component deprecated. It stays in the catalogue and keeps validating; its `x-catalogService` entry gets "
            "`deprecated: true` and a `deprecation` notice, and `/instructions` says it is deprecated. Standard and developer components "
            "cannot be deprecated through the API (**403 `component_read_only`**). **409 `component_already_deprecated`**; "
            "**422 `invalid_replacement`** when `replaced_by` is not another component of this catalog."
        ),
        responses={**_404_CATALOG, **_404_COMPONENT, **_403_READ_ONLY,
                   **_err(409, "The component is already deprecated.", {"detail": "Component 'StatusCard' is already deprecated.", "code": "component_already_deprecated"}),
                   **_err(422, "Malformed body or `invalid_replacement`.", {"detail": "replaced_by 'Nope' must be another component of this catalog.", "code": "invalid_replacement"}),
                   **_PERSISTENCE},
    )
    def deprecate_component(name: str, body: DeprecateComponentRequest = Body(), svc: CatalogService = Service) -> ComponentDetail:
        try:
            return ComponentDetail.of(svc.deprecate_api_component(name, body.reason, body.replaced_by))
        except UnknownComponentError:
            raise ApiError(404, "component_not_found", f"Unknown component '{name}'. Available: {', '.join(_available(svc))}", _available(svc)) from None
        except ProtectedComponentError as exc:
            raise ApiError(403, "component_read_only", str(exc)) from None
        except ComponentAlreadyDeprecatedError as exc:
            raise ApiError(409, "component_already_deprecated", str(exc)) from None
        except InvalidReplacementError as exc:
            raise ApiError(422, "invalid_replacement", str(exc)) from None
        except StoreError:
            raise ApiError(500, "persistence_error", "The component store could not be written; nothing was changed.") from None

    @router.get(
        "/components/{name}/history",
        response_model=ComponentHistory,
        response_model_by_alias=True,
        summary="Revision history of a component",
        description=(
            "Every published revision of an API-managed component, SemVer ascending: `version`, `status`, `sha256` (of the canonical JSON "
            "of its definition), `published_at`, `deprecated_at` and `deprecation`. Kept after the component is deleted (`live_version` is then null). "
            "Standard and developer components have no managed history (an empty list)."
        ),
        responses={**_404_CATALOG, **_404_COMPONENT},
    )
    def component_history(name: str, svc: CatalogService = Service) -> ComponentHistory:
        try:
            live, revisions = svc.component_history(name)
        except UnknownComponentError:
            raise ApiError(404, "component_not_found", f"Unknown component '{name}'. Available: {', '.join(_available(svc))}", _available(svc)) from None
        return ComponentHistory(name=name, live_version=live, revisions=[ComponentRevision.model_validate(r.model_dump(exclude={"definition"})) for r in revisions])

    @router.get(
        "/components/{name}/versions/{version}",
        response_model=ComponentRevisionDetail,
        response_model_by_alias=True,
        summary="One revision of a component",
        description="The revision's metadata and the definition it froze, in the same shape as `GET /components/{name}`.",
        responses={**_404_CATALOG, **_404_COMPONENT,
                   **_err(404, "No such component, or no revision with that version (`component_version_not_found`).",
                          {"detail": "Component 'StatusCard' has no revision 9.9.9. Revisions: 1.0.0", "code": "component_version_not_found"})},
    )
    def component_revision(name: str, version: str, svc: CatalogService = Service) -> ComponentRevisionDetail:
        try:
            rev = svc.component_revision(name, version)
        except UnknownComponentError:
            raise ApiError(404, "component_not_found", f"Unknown component '{name}'. Available: {', '.join(_available(svc))}", _available(svc)) from None
        except UnknownRevisionError:
            _, revisions = svc.component_history(name)
            known = [r.version for r in revisions]
            raise ApiError(404, "component_version_not_found", f"Component '{name}' has no revision {version}. Revisions: {', '.join(known) or 'none'}", known) from None
        return ComponentRevisionDetail(**rev.model_dump(exclude={"definition"}), component=ComponentDetail.of(rev.definition))

    return router
