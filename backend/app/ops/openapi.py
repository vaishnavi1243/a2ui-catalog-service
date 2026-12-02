"""OpenAPI decoration for the operational layer: security schemes, the role each operation needs, the 401/403/413/429
responses, 304 and the caching/request-id headers. Driven by the operation table so the contract cannot drift from the
enforcement."""

from __future__ import annotations

from typing import Any

from app.security import policy
from app.security.policy import OperationTable

_ERROR_REF = {"$ref": "#/components/schemas/ErrorResponse"}
_REQUEST_ID = {"X-Request-ID": {"description": "The request id: the inbound `X-Request-ID` when well-formed, else generated.", "schema": {"type": "string"}}}
_CACHE_HEADERS = {
    "ETag": {"description": "Strong validator. Send it back as `If-None-Match` to get `304`. For the live catalogue and for version snapshots it is the quoted sha256 (`X-Catalog-Sha256`).", "schema": {"type": "string"}},
    "Cache-Control": {"description": "`public, max-age=31536000, immutable` for version snapshots; `no-cache` (or `max-age=N`) for live resources; `no-store` for writes, errors, audit and metrics.", "schema": {"type": "string"}},
}


def _error(description: str, example: dict[str, Any]) -> dict[str, Any]:
    return {"description": description, "headers": _REQUEST_ID,
            "content": {"application/json": {"schema": _ERROR_REF, "example": example}}}


_401 = _error("No key, or an invalid key (`unauthenticated`). `WWW-Authenticate: Bearer` is sent.",
              {"detail": "Authentication required: send 'Authorization: Bearer <api key>' or 'X-API-Key: <api key>'.", "code": "unauthenticated", "request_id": "0123456789abcdef"})
_413 = _error("The request body is larger than `CATALOG_MAX_BODY_BYTES` (`payload_too_large`).",
              {"detail": "The request body exceeds 1048576 bytes.", "code": "payload_too_large", "request_id": "0123456789abcdef"})
_429 = _error("Write rate limit exceeded (`rate_limited`); `Retry-After` says when to retry.",
              {"detail": "Too many write requests; retry later.", "code": "rate_limited", "retry_after": 12, "request_id": "0123456789abcdef"})
_AUDIT_500 = _error("The audit log is unavailable (`audit_unavailable`); the write was not executed.",
                    {"detail": "The audit log is unavailable; the request was not executed and nothing was changed.", "code": "audit_unavailable", "request_id": "0123456789abcdef"})


def decorate(schema: dict[str, Any], table: OperationTable) -> dict[str, Any]:
    components = schema.setdefault("components", {})
    components.setdefault("securitySchemes", {}).update({
        "bearerAuth": {"type": "http", "scheme": "bearer", "description": "`Authorization: Bearer <api key>`. Keys are configured on the server (`CATALOG_AUTH_KEYS[_FILE]`); see docs/operations.md."},
        "apiKeyAuth": {"type": "apiKey", "in": "header", "name": "X-API-Key", "description": "Alternative to the bearer header."},
    })
    for path, methods in schema.get("paths", {}).items():
        for method, operation in methods.items():
            op = table.find(method.upper(), path)
            if op is None or not isinstance(operation, dict):
                continue
            responses = operation.setdefault("responses", {})
            if not op.public:
                operation["security"] = [{"bearerAuth": []}, {"apiKeyAuth": []}]
                operation["x-required-role"] = op.role
                responses.setdefault("401", _401)
                responses.setdefault("403", _error(f"The key's role is below `{op.role}` (`forbidden`, `required_role` names the role).",
                                                   {"detail": f"This operation needs the '{op.role}' role; 'ci' has the 'reader' role.", "code": "forbidden", "required_role": op.role, "request_id": "0123456789abcdef"}))
                when = "`writes` or `all`" if op.role != "reader" else "`all`"
                if op.group == policy.DOCS:
                    when = "`all`"
                operation["description"] = (operation.get("description") or "") + f"\n\n**Access:** role `{op.role}` or higher when `CATALOG_AUTH_MODE` is {when}; open when it is `disabled`."
            if method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
                responses.setdefault("413", _413)
            if op.write:
                responses.setdefault("429", _429)
                responses.setdefault("500", _AUDIT_500) if "500" not in responses else responses["500"].setdefault("description", "")
                responses["500"]["description"] = f"{responses['500'].get('description', '')} Also `audit_unavailable`: the audit log could not be written, nothing was executed.".strip()
            if op.cache in (policy.CATALOGUE, policy.LIVE, policy.SNAPSHOT, policy.SNAPSHOT_DETAIL):
                responses.setdefault("304", {"description": "Not modified: `If-None-Match` matched the current `ETag`. No body.", "headers": {**_REQUEST_ID, **_CACHE_HEADERS}})
                ok = responses.get("200")
                if isinstance(ok, dict):
                    ok.setdefault("headers", {}).update({**_CACHE_HEADERS, **_REQUEST_ID})
            else:
                for code, response in responses.items():
                    if code.startswith("2") and isinstance(response, dict):
                        response.setdefault("headers", {}).update(_REQUEST_ID)
    return schema
