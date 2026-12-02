"""The operational layer around the whole app (pure ASGI, one middleware).

Order of work for each HTTP request:

1. request id (accept a well-formed inbound `X-Request-ID`, else generate);
2. authentication / authorisation from the operation table (401/403 before anything else is read);
3. write rate limit; request body read with the size limit (413);
4. for a write: a `pending` audit record is made durable BEFORE the handler runs (audit unavailable -> 500 `audit_unavailable`,
   handler not run, nothing changed); after the handler the final record (same request id) is appended;
5. the handler runs; an unhandled error becomes a structured 5xx without internals;
6. headers: `X-Request-ID`, `ETag`/`Cache-Control`/304, `Vary`; metrics; one JSON access-log line.

Responses are buffered (they are small JSON documents), which is what makes the body hash, `If-None-Match` and the audit
outcome possible. Bodies and the application's own headers (`X-Catalog-*`) are passed through untouched.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass
from typing import Any

import anyio
from starlette.datastructures import Headers, MutableHeaders

from app.catalog.store import StoreCorruptedError, StoreError
from app.ops.audit import AuditUnavailableError, now_ms, outcome_of
from app.ops.context import OpsContext
from app.ops.logs import audit_logger, error_logger, log_access
from app.security import policy
from app.security.auth import ANONYMOUS, Principal, extract_key
from app.security.policy import Operation

REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._\-]{1,128}$")
IMMUTABLE_MAX_AGE = 31_536_000
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
BODY_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
HEADER_SHA256 = "x-catalog-sha256"

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]


@dataclass
class Result:
    status: int
    headers: MutableHeaders
    body: bytes


def _json_bytes(doc: Any) -> bytes:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def error_result(status: int, code: str, detail: str, request_id: str, headers: dict[str, str] | None = None, **extra: Any) -> Result:
    body = _json_bytes({"detail": detail, "code": code, **extra, "request_id": request_id})
    out = MutableHeaders(raw=[])
    out["content-type"] = "application/json"
    out["content-length"] = str(len(body))
    for name, value in (headers or {}).items():
        out[name] = value
    return Result(status, out, body)


def _etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    if header.strip() == "*":
        return True
    candidates = [part.strip() for part in header.split(",")]
    return any(c == etag or c == f"W/{etag}" for c in candidates)


class OpsMiddleware:
    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]], ctx: OpsContext) -> None:
        self.app = app
        self.ctx = ctx

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        ctx = self.ctx
        request_headers = Headers(scope=scope)
        inbound = request_headers.get("x-request-id")
        request_id = inbound if inbound and REQUEST_ID_PATTERN.match(inbound) else uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        method, path = scope["method"], scope["path"]
        client = (scope.get("client") or ("-", 0))[0]
        matched = ctx.table.match(method, path)
        op, params = matched if matched else (None, {})

        principal, result = self._authorize(op, method, request_headers, request_id)
        record: dict[str, Any] | None = None
        body = b""
        audit_final = False

        if result is None and op is not None and op.write:
            retry = ctx.limiter.check(f"key:{principal.name}" if principal is not ANONYMOUS else f"ip:{client}")
            if retry is not None:
                ctx.metrics.inc("catalog_rate_limited_total")
                result = error_result(429, "rate_limited", "Too many write requests; retry later.", request_id,
                                      {"Retry-After": str(retry)}, retry_after=retry)

        if result is None and method in BODY_METHODS:
            read = await self._read_body(request_headers, receive)
            if read is None:
                ctx.metrics.inc("catalog_body_too_large_total")
                result = error_result(413, "payload_too_large", f"The request body exceeds {ctx.settings.max_body_bytes} bytes.", request_id)
            else:
                body = read

        if op is not None and op.write:
            record = self._record(request_id, principal, client, method, path, op, params, body)
            if result is None:
                try:
                    await self._append({**record, "outcome": "pending", "status": None}, "pending")
                    audit_final = True
                except AuditUnavailableError:
                    result = error_result(500, "audit_unavailable", "The audit log is unavailable; the request was not executed and nothing was changed.", request_id)

        if result is None:
            result = await self._run(scope, receive, body, request_id)

        if record is not None:
            self._complete(record, result)
            try:
                await self._append({**record, "outcome": outcome_of(result.status), "status": result.status}, "final" if audit_final else "denied")
            except AuditUnavailableError:
                if audit_final:  # the change is already committed: flag it, never pretend the record exists
                    result.headers["X-Audit-Incomplete"] = "true"

        self._finalize(op, method, request_headers, result, request_id)
        route = op.template if op is not None else "unmatched"
        elapsed = time.perf_counter() - started
        self._observe(op, method, route, result, elapsed)
        if ctx.settings.access_log:
            log_access(
                {"event": "request", "ts": now_ms(), "request_id": request_id, "method": method, "path": path, "route": route,
                 "status": result.status, "duration_ms": round(elapsed * 1000, 2), "bytes": len(result.body),
                 "actor": principal.name, "role": principal.role, "client": client},
                quiet=op is not None and op.public,
            )
        await send({"type": "http.response.start", "status": result.status, "headers": result.headers.raw})
        await send({"type": "http.response.body", "body": result.body})

    # ---- authentication -------------------------------------------------------------------
    def _authorize(self, op: Operation | None, method: str, headers: Headers, request_id: str) -> tuple[Principal, Result | None]:
        ctx = self.ctx
        mode = ctx.settings.auth_mode
        if mode == "disabled" or (op is not None and op.public):
            return ANONYMOUS, None
        key = extract_key(headers)
        principal = ctx.keyring.authenticate(key) if key else None
        if op is None:  # not a known operation: fail closed (the application then answers 404/405)
            required = "reader" if mode == "all" else (None if method in SAFE_METHODS else "author")
        elif mode == "writes" and op.role == "reader":
            required = None
        else:
            required = op.role
        if required is None:
            return principal or ANONYMOUS, None
        if principal is None:
            reason = "invalid" if key else "missing"
            ctx.metrics.inc("catalog_auth_failures_total", {"reason": reason})
            challenge = 'Bearer realm="a2ui-catalog"' + (', error="invalid_token"' if key else "")
            detail = "The API key is not valid." if key else "Authentication required: send 'Authorization: Bearer <api key>' or 'X-API-Key: <api key>'."
            return ANONYMOUS, error_result(401, "unauthenticated", detail, request_id, {"WWW-Authenticate": challenge})
        if not principal.allows(required):
            ctx.metrics.inc("catalog_auth_failures_total", {"reason": "forbidden"})
            return principal, error_result(
                403, "forbidden", f"This operation needs the '{required}' role; '{principal.name}' has the '{principal.role}' role.",
                request_id, required_role=required)
        return principal, None

    # ---- body -------------------------------------------------------------------------------
    async def _read_body(self, headers: Headers, receive: Receive) -> bytes | None:
        limit = self.ctx.settings.max_body_bytes
        declared = headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > limit:
            return None
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                break
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > limit:
                return None
            chunks.append(chunk)
            if not message.get("more_body"):
                break
        return b"".join(chunks)

    # ---- the application ------------------------------------------------------------------
    async def _run(self, scope: Scope, receive: Receive, body: bytes, request_id: str) -> Result:
        delivered = False

        async def replay() -> MutableMapping[str, Any]:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        status = 500
        raw_headers: list[tuple[bytes, bytes]] = []
        chunks: list[bytes] = []

        async def capture(message: MutableMapping[str, Any]) -> None:
            nonlocal status, raw_headers
            if message["type"] == "http.response.start":
                status = message["status"]
                raw_headers = list(message.get("headers", []))
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        try:
            await self.app(scope, replay if scope["method"] in BODY_METHODS else receive, capture)
        except StoreCorruptedError:
            error_logger.exception("request %s: a store is corrupted", request_id)
            self.ctx.metrics.inc("catalog_unhandled_errors_total")
            return error_result(500, "store_corrupted", "A data store is corrupted; see the service log.", request_id)
        except (StoreError, OSError):
            error_logger.exception("request %s: a store or the disk failed", request_id)
            self.ctx.metrics.inc("catalog_unhandled_errors_total")
            return error_result(503, "store_unavailable", "The data store is unavailable (disk full, unreadable or read-only); see the service log.", request_id)
        except Exception:  # noqa: BLE001
            error_logger.exception("request %s: unhandled error", request_id)
            self.ctx.metrics.inc("catalog_unhandled_errors_total")
            return error_result(500, "internal_error", "Internal server error.", request_id)
        return Result(status, MutableHeaders(raw=raw_headers), b"".join(chunks))

    # ---- audit --------------------------------------------------------------------------------
    def _record(self, request_id: str, principal: Principal, client: str, method: str, path: str, op: Operation,
                params: dict[str, str], body: bytes) -> dict[str, Any]:
        name, version = params.get("name"), params.get("version")
        requested: Any = None
        if body:
            try:
                requested = json.loads(body)
            except (ValueError, UnicodeDecodeError):
                requested = None
        if isinstance(requested, dict):
            name = name or (requested.get("name") if isinstance(requested.get("name"), str) else None)
            version = version or (requested.get("version") if isinstance(requested.get("version"), str) else None)
        return {
            "ts": now_ms(), "request_id": request_id, "actor": {"name": principal.name, "role": principal.role}, "client": client,
            "method": method, "path": path, "action": op.action, "catalog": params.get("catalog") or self.ctx.default_slug(),
            "target": {"name": name, "version": version}, "content_sha256": None,
            "request_sha256": hashlib.sha256(body).hexdigest() if body else None,
        }

    @staticmethod
    def _complete(record: dict[str, Any], result: Result) -> None:
        """Fill in what only the response knows: the produced version/name and the content hash."""
        record["ts"] = now_ms()
        if not 200 <= result.status < 300 or not result.body:
            return
        try:
            produced = json.loads(result.body)
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(produced, dict):
            return
        target = record["target"]
        if target["name"] is None and isinstance(produced.get("name"), str):
            target["name"] = produced["name"]
        if target["version"] is None and isinstance(produced.get("version"), str):
            target["version"] = produced["version"]
        if isinstance(produced.get("sha256"), str):
            record["content_sha256"] = produced["sha256"]

    async def _append(self, record: dict[str, Any], phase: str) -> None:
        metrics = self.ctx.metrics
        try:
            await anyio.to_thread.run_sync(self.ctx.audit.append, record)
        except AuditUnavailableError:
            metrics.inc("catalog_audit_failures_total", {"phase": phase})
            error_logger.error("audit record not written: request_id=%s action=%s phase=%s", record["request_id"], record["action"], phase)
            raise
        metrics.inc("catalog_audit_writes_total", {"phase": phase})
        audit_logger.debug("audit record written: request_id=%s phase=%s", record["request_id"], phase)

    # ---- headers ------------------------------------------------------------------------------
    def _finalize(self, op: Operation | None, method: str, request_headers: Headers, result: Result, request_id: str) -> None:
        ctx, headers = self.ctx, result.headers
        headers["X-Request-ID"] = request_id
        if ctx.auth_enabled:
            existing = headers.get("vary")
            headers["Vary"] = f"{existing}, Authorization, X-API-Key" if existing else "Authorization, X-API-Key"
        if "cache-control" in headers:
            return
        if result.status >= 400 or method != "GET" or (op is not None and op.cache == policy.NOSTORE):
            headers["Cache-Control"] = "no-store"
            return
        if op is None or op.cache == policy.NONE or result.status != 200:
            return
        visibility = "private" if ctx.settings.auth_mode == "all" else "public"  # a shared cache must not serve keyed responses
        etag = self._etag(op, headers, result.body)
        if op.cache == policy.SNAPSHOT:
            headers["Cache-Control"] = f"{visibility}, max-age={IMMUTABLE_MAX_AGE}, immutable"
        elif ctx.settings.live_max_age_seconds > 0:
            headers["Cache-Control"] = f"{visibility}, max-age={ctx.settings.live_max_age_seconds}"
        else:
            headers["Cache-Control"] = "no-cache"
        headers["ETag"] = etag
        if _etag_matches(request_headers.get("if-none-match"), etag):
            for name in ("content-length", "content-type"):
                if name in headers:
                    del headers[name]
            result.status, result.body = 304, b""

    @staticmethod
    def _etag(op: Operation, headers: MutableHeaders, body: bytes) -> str:
        sha = headers.get(HEADER_SHA256)
        if sha and op.cache in (policy.CATALOGUE, policy.SNAPSHOT):
            return f'"{sha}"'
        if sha and op.cache == policy.SNAPSHOT_DETAIL:
            try:
                deprecated = bool(json.loads(body).get("deprecation"))
            except (ValueError, AttributeError, UnicodeDecodeError):
                deprecated = False
            return f'"{sha}-deprecated"' if deprecated else f'"{sha}"'
        return f'"{hashlib.sha256(body).hexdigest()}"'

    # ---- metrics ------------------------------------------------------------------------------
    def _observe(self, op: Operation | None, method: str, route: str, result: Result, elapsed: float) -> None:
        metrics = self.ctx.metrics
        metrics.observe_request(method, route, result.status, elapsed)
        if op is None or not op.write:
            return
        if result.status == 409:
            metrics.inc("catalog_conflicts_total")
        if result.status == 201 and op.action == "version.publish":
            metrics.inc("catalog_publishes_total", {"kind": "catalogue_version"})
        if result.status == 201 and op.action in ("component.publish", "component.register"):
            metrics.inc("catalog_publishes_total", {"kind": "component"})
