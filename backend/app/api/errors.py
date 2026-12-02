"""Uniform error responses: every non-2xx body is {"detail": ..., "code": "<stable_code>"}."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException


class ErrorResponse(BaseModel):
    detail: str | list[Any] = Field(description="Human-readable message (string), or the list of request-validation problems.")
    code: str = Field(description="Stable machine-readable code, e.g. 'component_not_found', 'invalid_request'.")
    available: list[str] | None = Field(default=None, description="For not-found errors: valid names to choose from.")
    existing_sha256: str | None = Field(default=None, description="`catalog_version_immutable` only: the hash already published for that version.")
    offered_sha256: str | None = Field(default=None, description="`catalog_version_immutable` only: the hash of the catalogue that was offered.")

    request_id: str | None = Field(default=None, description="The request id (also the `X-Request-ID` response header). Present on errors produced by the operational layer (401, 403, 413, 429, 5xx); errors that existed before keep their original body and carry the id in the header only.")
    required_role: str | None = Field(default=None, description="`forbidden` only: the role the operation needs.")
    retry_after: int | None = Field(default=None, description="`rate_limited` only: seconds to wait (also the `Retry-After` header).")

    model_config = {"json_schema_extra": {"examples": [
        {"detail": "Unknown component 'KpiCrad'. Available: ...", "code": "component_not_found", "available": ["KpiCard", "Text"]},
        {"detail": ["schema.properties.id: 'id' is reserved by the protocol and cannot be declared."], "code": "invalid_component_definition"},
    ]}}


class ApiError(HTTPException):
    def __init__(
        self, status_code: int, code: str, message: str | list[str], available: list[str] | None = None, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(status_code=status_code, detail=message)
        self.code = code
        self.available = available
        self.extra = extra


_STATUS_CODES = {404: "not_found", 405: "method_not_allowed", 400: "bad_request", 403: "forbidden", 409: "conflict"}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        body = {"detail": exc.detail, "code": exc.code}
        if exc.available is not None:
            body["available"] = exc.available
        if exc.extra:
            body.update(exc.extra)
        return JSONResponse(body, status_code=exc.status_code)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse({"detail": exc.detail, "code": _STATUS_CODES.get(exc.status_code, "http_error")}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"detail": jsonable_encoder(exc.errors()), "code": "invalid_request"}, status_code=422)
