"""The operation table: for every (method, path) the minimum role, its route group, whether it is a write (audited,
rate limited) and how its response may be cached. The authorisation middleware, the audit log, the metrics labels, the
caching rules and the OpenAPI security documentation all read this one table, and a test fails when a route of the app
is missing from it, so a new route cannot be left unprotected by accident.

Templates are written relative to the API prefix, e.g. `/catalogs/{catalog}/versions/{version}`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# groups (used by the tests and docs/operations.md)
PUBLIC, READ, VALIDATE, DRAFT_WRITE, PUBLISH, ADMIN, DOCS = "public", "read", "validate", "draft_write", "publish", "admin", "docs"

# cache classes
CATALOGUE = "catalogue"  # the live document: ETag = its sha256 (X-Catalog-Sha256)
LIVE = "live"  # changes when the catalogue changes: ETag = hash of the body, revalidate
SNAPSHOT = "snapshot"  # derived from one frozen version only: ETag = the version's sha256, immutable
SNAPSHOT_DETAIL = "snapshot_detail"  # a version record: its status can change once (deprecation), so it revalidates
NOSTORE = "nostore"
NONE = "none"  # left as the application produced it


@dataclass(frozen=True)
class Operation:
    method: str
    template: str  # relative to the API prefix, `{x}` marks a path parameter
    role: str  # minimum role (cumulative); ignored for PUBLIC
    group: str
    cache: str
    action: str | None = None  # set for writes: the audit action
    write: bool = False

    @property
    def public(self) -> bool:
        return self.group == PUBLIC


_SC = "/catalogs/{catalog}"
_LG = "/catalog"
_VER = f"{_SC}/versions/{{version}}"

# (method, template, role, group, cache, action)
_TABLE: list[tuple[str, str, str, str, str, str | None]] = [
    ("GET", "/catalogs", "reader", READ, LIVE, None),
    ("GET", _SC, "reader", READ, CATALOGUE, None),
    ("GET", f"{_SC}/components", "reader", READ, LIVE, None),
    ("GET", f"{_SC}/components/{{name}}", "reader", READ, LIVE, None),
    ("GET", f"{_SC}/schema", "reader", READ, LIVE, None),
    ("GET", f"{_SC}/instructions", "reader", READ, LIVE, None),
    ("POST", f"{_SC}/validate", "reader", VALIDATE, NOSTORE, None),
    ("GET", f"{_SC}/versions", "reader", READ, LIVE, None),
    ("GET", _VER, "reader", READ, SNAPSHOT_DETAIL, None),
    ("GET", f"{_VER}/components", "reader", READ, SNAPSHOT, None),
    ("GET", f"{_VER}/components/{{name}}", "reader", READ, SNAPSHOT, None),
    ("GET", f"{_VER}/schema", "reader", READ, SNAPSHOT, None),
    ("GET", f"{_VER}/instructions", "reader", READ, SNAPSHOT, None),
    ("POST", f"{_VER}/validate", "reader", VALIDATE, NOSTORE, None),
    ("GET", f"{_SC}/drafts", "reader", READ, LIVE, None),
    ("GET", f"{_SC}/drafts/{{name}}", "reader", READ, LIVE, None),
    ("GET", f"{_SC}/components/{{name}}/history", "reader", READ, LIVE, None),
    ("GET", f"{_SC}/components/{{name}}/versions/{{version}}", "reader", READ, LIVE, None),
    ("GET", _LG, "reader", READ, CATALOGUE, None),
    ("GET", f"{_LG}/components", "reader", READ, LIVE, None),
    ("GET", f"{_LG}/components/{{name}}", "reader", READ, LIVE, None),
    ("GET", f"{_LG}/schema", "reader", READ, LIVE, None),
    ("GET", f"{_LG}/instructions", "reader", READ, LIVE, None),
    ("POST", f"{_LG}/validate", "reader", VALIDATE, NOSTORE, None),
    # writes
    ("POST", f"{_SC}/drafts", "author", DRAFT_WRITE, NOSTORE, "draft.create"),
    ("PUT", f"{_SC}/drafts/{{name}}", "author", DRAFT_WRITE, NOSTORE, "draft.update"),
    ("DELETE", f"{_SC}/drafts/{{name}}", "author", DRAFT_WRITE, NOSTORE, "draft.delete"),
    ("POST", f"{_SC}/versions", "publisher", PUBLISH, NOSTORE, "version.publish"),
    ("POST", f"{_VER}/deprecate", "publisher", PUBLISH, NOSTORE, "version.deprecate"),
    ("POST", f"{_SC}/drafts/{{name}}/publish", "publisher", PUBLISH, NOSTORE, "component.publish"),
    ("POST", f"{_SC}/components/{{name}}/deprecate", "publisher", PUBLISH, NOSTORE, "component.deprecate"),
    ("POST", f"{_SC}/components", "publisher", PUBLISH, NOSTORE, "component.register"),
    ("DELETE", f"{_SC}/components/{{name}}", "publisher", PUBLISH, NOSTORE, "component.delete"),
    ("POST", f"{_LG}/components", "publisher", PUBLISH, NOSTORE, "component.register"),
    ("DELETE", f"{_LG}/components/{{name}}", "publisher", PUBLISH, NOSTORE, "component.delete"),
    # operations
    ("GET", "/audit", "admin", ADMIN, NOSTORE, None),
]
# paths outside the API prefix
_ROOT_TABLE: list[tuple[str, str, str, str, str, str | None]] = [
    ("GET", "/health", "reader", PUBLIC, NOSTORE, None),
    ("GET", "/ready", "reader", PUBLIC, NOSTORE, None),
    ("GET", "/metrics", "admin", ADMIN, NOSTORE, None),
    ("GET", "/openapi.json", "reader", DOCS, NONE, None),
    ("GET", "/docs", "reader", DOCS, NONE, None),
    ("GET", "/docs/oauth2-redirect", "reader", DOCS, NONE, None),
    ("GET", "/redoc", "reader", DOCS, NONE, None),
]

_PARAM = re.compile(r"\\\{(\w+)\\\}")


class OperationTable:
    def __init__(self, api_prefix: str) -> None:
        self.api_prefix = api_prefix.rstrip("/")
        self.operations: list[Operation] = []
        self._compiled: list[tuple[re.Pattern[str], Operation]] = []
        rows = [(m, f"{self.api_prefix}{t}", r, g, c, a) for m, t, r, g, c, a in _TABLE] + _ROOT_TABLE
        for method, template, role, group, cache, action in rows:
            op = Operation(method, template, role, group, cache, action, write=action is not None)
            self.operations.append(op)
            self._compiled.append((re.compile("^" + _PARAM.sub(r"(?P<\1>[^/]+)", re.escape(template)) + "$"), op))

    def match(self, method: str, path: str) -> tuple[Operation, dict[str, str]] | None:
        path = path.rstrip("/") or "/"
        for pattern, op in self._compiled:
            if op.method == method:
                found = pattern.match(path)
                if found:
                    return op, found.groupdict()
        return None

    def find(self, method: str, template: str) -> Operation | None:
        """Exact lookup by the template an OpenAPI path uses (e.g. in the OpenAPI decoration and the coverage test)."""
        for op in self.operations:
            if op.method == method and op.template == template:
                return op
        return None
