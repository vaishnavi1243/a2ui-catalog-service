"""Operational endpoints: readiness, metrics and the audit log. Mounted by `create_app` (not part of the catalogue routes).

`/health` stays in `app/main.py`. Access rules come from the operation table: `/ready` is always open, `/metrics` and
`/api/v1/audit` need the `admin` role whenever authentication is enabled.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field, ValidationError

from app.api.errors import ApiError, ErrorResponse
from app.ops.audit import MAX_LIST_LIMIT, AuditUnavailableError, normalize_since
from app.ops.metrics import CONTENT_TYPE
from app.ops.context import OpsContext


def _ctx(request: Request) -> OpsContext:
    return request.app.state.ops


class ReadyReason(BaseModel):
    check: str = Field(description="`catalogues`, `stores`, `data_dir` or `audit`.")
    detail: str


class ReadyStatus(BaseModel):
    status: Literal["ready", "not_ready"]
    reasons: list[ReadyReason] = Field(default_factory=list, description="Why the instance is not ready (empty when ready).")
    request_id: str | None = None


class AuditActor(BaseModel):
    name: str
    role: str


class AuditTarget(BaseModel):
    name: str | None = None
    version: str | None = None


class AuditRecord(BaseModel):
    ts: str = Field(description="UTC time, millisecond precision, `Z`.")
    request_id: str
    actor: AuditActor
    client: str | None = None
    method: str
    path: str
    action: str | None = Field(default=None, description="`version.publish`, `version.deprecate`, `draft.create`, `draft.update`, `draft.delete`, `component.publish`, `component.deprecate`, `component.register`, `component.delete`.")
    catalog: str | None = None
    target: AuditTarget
    outcome: Literal["pending", "success", "denied", "conflict", "error"]
    status: int | None = Field(default=None, description="HTTP status; null while `pending`.")
    content_sha256: str | None = Field(default=None, description="Hash of the content the write produced, when the API reports one (a catalogue version's sha256).")
    request_sha256: str | None = Field(default=None, description="sha256 of the request body bytes, when there was a body.")


class AuditPage(BaseModel):
    records: list[AuditRecord]
    next_cursor: str | None = Field(description="Pass as `cursor` to read the following page; null at the end of the log.")
    corrupt_lines: int = Field(description="Lines in the scanned range that were not valid JSON objects and were skipped.")
    corrupt_line_numbers: list[int] = Field(description="Up to 20 of their 1-based line numbers.")


ops_router = APIRouter()

_READY_200 = {"content": {"application/json": {"example": {"status": "ready", "reasons": []}}}}
_READY_503 = {"model": ReadyStatus, "description": "At least one check failed.",
              "content": {"application/json": {"example": {"status": "not_ready", "reasons": [{"check": "stores", "detail": "the version store of catalogue 'arka' is unreadable or corrupted"}], "request_id": "0123456789abcdef"}}}}


@ops_router.get("/ready", tags=["meta"], summary="Readiness check", response_model=ReadyStatus, responses={200: _READY_200, 503: _READY_503},
                description="**200** only when the catalogues are loaded and build, the store files still validate and the data and audit locations are writable; otherwise **503** with the reasons (no file paths). Never needs a key. Use it as the orchestrator's readiness probe and `/health` as the liveness probe.")
def ready(request: Request) -> Any:
    ctx = _ctx(request)
    reasons = ctx.readiness.evaluate(ctx.get_hub())
    request_id = request.scope.get("state", {}).get("request_id")
    if reasons:
        body = ReadyStatus(status="not_ready", reasons=[ReadyReason(check=r.check, detail=r.detail) for r in reasons], request_id=request_id)
        return JSONResponse(body.model_dump(), status_code=503)
    return ReadyStatus(status="ready", request_id=request_id)


@ops_router.get("/metrics", tags=["meta"], summary="Prometheus metrics", response_class=PlainTextResponse,
                description="Prometheus text exposition format (counters of requests by method/route/status, auth failures, publishes, conflicts, audit writes and failures; a request-duration histogram; gauges of catalogues, versions and components). Needs the `admin` role when authentication is enabled. Bind it to an internal interface or restrict it at the proxy: it is open when `CATALOG_AUTH_MODE=disabled`.",
                responses={200: {"content": {"text/plain": {"example": "# TYPE catalog_http_requests_total counter\ncatalog_http_requests_total{method=\"GET\",route=\"/health\",status=\"200\"} 3\n"}}}})
def metrics(request: Request) -> PlainTextResponse:
    ctx = _ctx(request)
    return PlainTextResponse(ctx.metrics.render(ctx.gauges()), media_type=CONTENT_TYPE)


def build_audit_router(prefix: str) -> APIRouter:
    router = APIRouter()

    @router.get(
        f"{prefix}/audit", tags=["meta"], summary="Read the audit log", response_model=AuditPage,
        description=("Records of every write attempt, oldest first. Needs the `admin` role when authentication is enabled. A write has a `pending` record "
                     "(written before the change) and a final record with the same `request_id`; a refused attempt (401/403/413/429) has one `denied` record. "
                     "Filters combine with AND. Page with `limit` and `cursor`. Lines that are not valid JSON are skipped and counted in `corrupt_lines`."),
        responses={503: {"model": ErrorResponse, "description": "The audit log cannot be read (`audit_unavailable`).",
                         "content": {"application/json": {"example": {"detail": "The audit log cannot be read.", "code": "audit_unavailable"}}}}},
    )
    def read_audit(
        request: Request,
        catalog: Annotated[str | None, Query(description="Catalogue slug.")] = None,
        actor: Annotated[str | None, Query(description="Actor name (the configured key name).")] = None,
        outcome: Annotated[Literal["pending", "success", "denied", "conflict", "error"] | None, Query(description="Outcome.")] = None,
        action: Annotated[str | None, Query(description="Audit action, e.g. `version.publish`.")] = None,
        since: Annotated[datetime | None, Query(description="Only records at or after this time (ISO 8601; no offset means UTC).")] = None,
        limit: Annotated[int, Query(ge=1, le=MAX_LIST_LIMIT, description="Page size.")] = 100,
        cursor: Annotated[str | None, Query(pattern=r"^\d{1,12}$", description="`next_cursor` of the previous page.")] = None,
    ) -> AuditPage:
        ctx = _ctx(request)
        try:
            page = ctx.audit.read(catalog=catalog, actor=actor, outcome=outcome, action=action,
                                  since=normalize_since(since) if since else None, limit=limit, cursor=int(cursor or 0))
        except AuditUnavailableError:
            raise ApiError(503, "audit_unavailable", "The audit log cannot be read.") from None
        records, unusable = [], 0
        for raw in page.records:
            try:
                records.append(AuditRecord.model_validate(raw))
            except ValidationError:  # valid JSON but not an audit record (hand-edited): counted like a corrupt line
                unusable += 1
        return AuditPage(records=records, next_cursor=page.next_cursor, corrupt_lines=page.corrupt_lines + unusable,
                         corrupt_line_numbers=page.corrupt_line_numbers)

    return router
