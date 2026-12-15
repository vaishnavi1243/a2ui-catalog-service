# A2UI Catalog Service

An independent REST API for **A2UI v1.0** component catalogs. It serves several catalogs side by side: the generic
`default` catalog (official Basic Catalog components plus custom ones) and the `arka` catalog (ARKA's analytics
components, exactly as ARKA's contract defines them). For each catalog it generates the catalog JSON and schemas from one
registry, serves LLM-friendly instructions, and validates components and whole A2UI payloads with structured errors.

Scope: the API only. No LLM, agent, UI/renderer or database. Production readiness (SPR 2): optional API-key authentication with roles, an audit log, ETag/Cache-Control, request ids, `/ready`, `/metrics`, limits, a Dockerfile and operations documentation. Custom components can be registered through the API and are persisted to a JSON file; catalogue versions are frozen with a hash and persisted likewise.

| Doc | What |
|---|---|
| [docs/arka-catalog.md](docs/arka-catalog.md) | The ARKA catalog: contract, metadata, how it differs from `default`, how to update it |
| [docs/consuming-the-api.md](docs/consuming-the-api.md) | Connect from another application; endpoints, error codes, examples |
| [docs/adding-components.md](docs/adding-components.md) | Add a custom component without touching registry code |
| [docs/versioning.md](docs/versioning.md) | Immutable catalogue versions and hashes, component lifecycle, compatibility promises, SDK/protocol considerations |
| [docs/operations.md](docs/operations.md) | Operating the service: every setting, auth and key rotation, audit log, caching, health/readiness/metrics, backup/restore, limitations |
| [docs/spr2-implementation-report.md](docs/spr2-implementation-report.md) | SPR 2 (production readiness): files, tests run, decisions, limitations |
| [docs/spr1-implementation-report.md](docs/spr1-implementation-report.md) | SPR 1 (versions, hashes, lifecycle): files, tests run, decisions |
| [docs/decision-log.md](docs/decision-log.md) | Architecture decisions and assumptions |
| [docs/implementation-report-final.md](docs/implementation-report-final.md) | Catalog API milestone: what is tested vs unverified |
| [docs/implementation-report-persistence.md](docs/implementation-report-persistence.md) | Persistent registration milestone: report |

## Setup

Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
cd backend
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt
.venv/bin/uvicorn app.main:app --port 8000          # restart after code changes (no --reload)
.venv/bin/python -m pytest -q                       # full suite (ARKA_CATALOG_PATH=<ARKA catalogue json> also runs the drift check)
```

* Swagger UI http://127.0.0.1:8000/docs, ReDoc `/redoc`, contract `/openapi.json`, health `/health`.
* Settings via env vars (`CATALOG_CATALOG_ID`, `CATALOG_CATALOG_TITLE`, `CATALOG_CATALOG_VERSION`, ...), see `backend/app/core/config.py`; every setting is tabulated in [docs/operations.md](docs/operations.md).
* Readiness `/ready`, Prometheus `/metrics`, audit log `GET /api/v1/audit` (the last two need an admin key when authentication is on).

### Production (SPR 2)

```bash
export CATALOG_AUTH_MODE=writes                      # disabled (default, open) | writes | all
export CATALOG_AUTH_KEYS_FILE=/etc/a2ui/keys.json    # {"<key or sha256:digest>": {"name": "ci", "role": "publisher"}}; chmod 600
.venv/bin/uvicorn app.main:app --port 8000            # refuses to start if auth is on and no valid key is configured
curl -H "Authorization: Bearer $KEY" -X POST $A/catalogs/arka/versions    # or  -H "X-API-Key: $KEY"
```

Roles `reader` < `author` < `publisher` < `admin`; every write is audited; `GET`s carry `ETag`/`Cache-Control` (`304` on `If-None-Match`);
`X-Request-ID` is on every response. A `Dockerfile` and `docker-compose.example.yml` are provided. Single instance only. See [docs/operations.md](docs/operations.md).

## Catalogs

| slug | `catalogId` | version | What it is |
|---|---|---|---|
| `default` | `https://a2ui-catalog-service.local/catalogs/default/v1_0/catalog.json` | `0.1.0` (`CATALOG_CATALOG_VERSION`) | 18 official components + `KpiCard`, `RevenueChart`, `DataTable`. Unchanged. |
| `arka` | `urn:arka:catalog:analytics:1.3.0` | `1.3.0` | ARKA's 10 analytics components: `Column`, `Text`, `Notice`, `KpiCard`, `FollowUpButton`, `DataTable`, `BarChart`, `LineChart`, `VegaLiteChart`, `FlourishChart`. No official components, no functions. See [docs/arka-catalog.md](docs/arka-catalog.md). |

Each catalog has its own registry, validator, version and custom-component store file, so **the same component name can have
different definitions in different catalogs** (`KpiCard` and `DataTable` do). A component name is unique only inside its catalog.

## API at a glance (base `/api/v1`)

The catalog is always explicit: `/api/v1/catalogs/{catalog}/...`. The original `/api/v1/catalog/...` paths still work and
always mean `default`. Every catalog-scoped response carries `X-Catalog-Slug`, `X-Catalog-Id` and `X-Catalog-Version`; on the
explicit form the list and validate bodies also carry a `catalog` object. An unknown catalog is `404 catalog_not_found`.

```bash
A=http://127.0.0.1:8000/api/v1
curl $A/catalogs                                     # which catalogs exist: slug, catalogId, version, links
C=$A/catalogs/arka                                   # pick one: default | arka
curl $C                                              # generated A2UI v1.0 catalog document
curl "$C/components?category=charts"                 # list/filter: kind, source, category, tag, q
curl $C/components/KpiCard                           # definition, schema, examples, renderer + application metadata
curl $C/schema                                       # catalog + common types + agent-to-renderer schema
curl $C/instructions                                 # text/plain usage instructions for prompts
curl -X POST $C/validate -H 'content-type: application/json' -d @request.json
curl -X POST $C/components -H 'content-type: application/json' -d @component.json   # register in THIS catalog (persisted)
curl -X DELETE $C/components/StatusCard                                              # delete a registered one
curl $A/catalog/components/KpiCard                   # legacy alias == $A/catalogs/default/components/KpiCard
```

Validate an ARKA surface (note the `@path` bindings and the ARKA `catalogId`):

```bash
curl -s -X POST $A/catalogs/arka/validate -H 'content-type: application/json' -d '{"payload": [{"version": "1.0",
  "createSurface": {"surfaceId": "answer-1", "catalogId": "urn:arka:catalog:analytics:1.3.0", "components": [
    {"id": "root", "component": "Column", "children": ["table"]},
    {"id": "table", "component": "DataTable", "caption": {"@path": "/table/caption"},
     "columns": {"@path": "/table/columns"}, "rows": {"@path": "/table/rows"}}],
   "dataModel": {"table": {"caption": "Revenue", "columns": [{"key": "m", "label": "Unit"}], "rows": [{"m": "BU-01"}]}}}}]}'
# -> {"valid": true, "errors": [], "checked_components": 2, "catalog": {"slug": "arka", "catalog_id": "urn:arka:catalog:analytics:1.3.0", "version": "1.3.0"}}
```

`/validate` takes exactly one of `component` or `payload` (an A2UI message or list of messages; `"partial": true` for a
fragment of an existing surface). It always returns 200 with all problems found:

```json
{"valid": false, "checked_components": 2, "errors": [{
  "code": "dangling_reference",
  "message": "Component 'root' references 'ghost' in 'children[1]', but no component has that id.",
  "path": "/1/updateComponents/components/0/children/1",
  "component_id": "root", "surface_id": "dash", "reference": "ghost"}]}
```

Non-2xx responses are `{"detail": ..., "code": ...}` (404 `component_not_found` / `not_found`, 405, 422 `invalid_request`; SPR 2 adds 401 `unauthenticated`, 403 `forbidden`, 413, 429, 5xx, which also carry `request_id`).
Full error-code table: [docs/consuming-the-api.md](docs/consuming-the-api.md).

## Versions and component lifecycle

Every catalog (any slug, not only `arka`) can freeze its current document as an **immutable, hash-identified version** and
validate against it later, and its API-managed components go through `draft` -> `published` -> `deprecated`. Full description in
[docs/versioning.md](docs/versioning.md); endpoints on the explicit form `/api/v1/catalogs/{catalog}/...`:

```bash
C=http://127.0.0.1:8000/api/v1/catalogs/arka
curl -s -X POST $C/versions -H 'content-type: application/json' -d '{"notes": "release"}'  # 201 freeze (200 if already published identically)
curl -s $C/versions                                     # versions in SemVer order, latest
curl -s $C/versions/1.3.0 -D -                          # frozen document; X-Catalog-Sha256 header
curl -s -X POST $C/versions/1.3.0/validate -H 'content-type: application/json' -d @request.json
curl -s -X POST $C/versions/1.3.0/deprecate -H 'content-type: application/json' -d '{"reason": "superseded"}'
curl -s -X POST $C/drafts -H 'content-type: application/json' -d @component.json      # draft (not live)
curl -s -X POST $C/drafts/StatusCard/publish                                          # publish: validated, immutable revision
curl -s -X POST $C/components/StatusCard/deprecate -H 'content-type: application/json' -d '{"reason": "x", "replaced_by": "StatusCardV2"}'
curl -s $C/components/StatusCard/history
```

## Custom components: register, delete, persistence

Components come from three **sources**, shown as `source` on every component and filterable with `GET /components?source=`:

| source | Where it lives | Can be deleted via API |
|---|---|---|
| `standard` | Official A2UI v1.0 Basic Catalog (from the SDK) | No (403) |
| `developer` | Python packages in `backend/app/catalog/custom/` (source control) | No (403) |
| `api` | `data/custom_components.json` (catalog `default`) or `data/custom_components.<catalog>.json`, created with `POST /catalogs/{catalog}/components` | Yes |

### Register with Swagger UI

1. Start the service and open http://127.0.0.1:8000/docs.
2. Expand **POST /api/v1/catalogs/{catalog}/components**, enter `default` (or `arka`) as `catalog`, click **Try it out**. The body is pre-filled with a complete `StatusCard`
   example (pick *Minimal component* from the examples dropdown for a smaller one).
3. Click **Execute**. Expect **201** with the registered component and a `Location` header.
4. Check it: `GET /components/StatusCard`, `GET /catalog`, or validate with `POST /validate`
   (`{"component": {"id": "s1", "component": "StatusCard", "title": "API", "status": "ok"}}`).

Request body: `name`, `description`, `category`, `tags`, `version`, `schema`, `examples`, `renderer`. `schema` lists only your
properties (`properties`, `required`, `description`); the service adds the protocol parts (`component`, `weight`). Use official
types through `$ref`, e.g. `"$ref": "common_types.json#/$defs/DynamicString"` (allowed: `DynamicString`, `DynamicNumber`,
`DynamicBoolean`, `DynamicValue`, `DynamicStringList`, `DataBinding`, `FunctionCall`, `Child`, `ChildList`, `ComponentId`,
`Action`, `CheckRule`). Examples are validated against the new catalog and must pass. `renderer` is descriptive text only:
**no code is accepted or executed**.

| Result | Status | `code` |
|---|---|---|
| Registered | 201 | |
| Name already used by any source | 409 | `component_exists` |
| Definition unacceptable (every problem listed in `detail`) | 422 | `invalid_component_definition` |
| Malformed body (wrong types, unknown fields such as `kind`/`source`/`path`) | 422 | `invalid_request` |
| Store could not be written (nothing changed) | 500 | `persistence_error` |

Rejected: reserved name (`Surface`), names colliding with any component, reserved properties (`component`, `id`, `weight`,
`accessibility`, `metadata`, `catalogId`, anything starting with `@`), top-level keys other than `properties`/`required`/
`description`/`type`, `$id`/`$schema`/`$defs`/`$anchor`, any `$ref` other than the allowed common types, unsafe regular
expressions (checked with the SDK's analyser), invalid JSON Schema, schemas over 50 KB or deeper than 20 levels, examples that
do not validate or describe another component.

### Delete

In Swagger: **DELETE /api/v1/catalogs/{catalog}/components/{name}**, enter the name, Execute. **204** on success; **404** unknown name;
**403** `component_read_only` for `standard` and `developer` components. The catalog, schema, instructions and validator reflect
the deletion immediately.

### Where definitions are stored and how startup works

* File: `<project root>/data/custom_components.json` for `default`, `custom_components.<catalog>.json` for every other catalog
  (override the directory with `CATALOG_DATA_DIR`; the API never accepts a path). Registration and deletion touch only the
  selected catalog's file and registry. The directory and an empty store per catalog are created on first start. `data/` is git-ignored.
  `arka`'s ten contract components are `developer` components: read-only, so they cannot be deleted or shadowed.
* At startup the service registers standard components, then developer-defined ones, then loads the file. A saved name that
  collides with a standard or developer component stops startup (`StoreConflictError`) rather than discarding either.
* Format: `{"format_version": 2, "components": [ <definition>, ... ], "drafts": [...], "history": {...}}`. An empty store (and a
  format 1 file, `{"format_version": 1, "components": [...]}`, which still loads with every component counted as published) has no drafts or
  history; the first draft or published revision writes format 2. Each definition has the fields of the POST body, with
  `schema` in full A2UI catalog form. `kind`/`source` are implied by the file. Example:

```json
{
  "format_version": 1,
  "components": [
    {
      "name": "StatusCard",
      "description": "A card showing the health of a service or process: ...",
      "schema": {"type": "object", "description": "...", "properties": {"component": {"const": "StatusCard"}, "title": {"$ref": "common_types.json#/$defs/DynamicString"}, "...": "..."}, "required": ["component", "title", "status"]},
      "category": "data-display", "tags": ["status", "health", "card"], "version": "1.0.0",
      "examples": [{"title": "Healthy service", "description": "Static values.", "component": {"id": "apiStatus", "component": "StatusCard", "title": "API", "status": "ok"}}],
      "renderer": {"renderer_id": "custom.status-card", "frameworks": ["react"], "min_renderer_version": "1.0.0"}
    }
  ]
}
```

### Writes are safe, in one process

Each change is serialised first, written to a temporary file in the same directory (fsync), then atomically moved over the
store with `os.replace`. An in-process lock serialises registration and deletion, and the registry changes only after the file
write succeeded, so a failed write leaves both the file and the registry untouched. The file is created owner-readable only (`0600`).

### If the store is corrupted

If `custom_components.json` is not valid JSON, has the wrong shape or version, contains an invalid definition or a duplicate name, or (format 2) a history revision whose hash does not match its definition,
the service **refuses to start** with `StoreCorruptedError` naming the file and the reason (uvicorn exits with code 3). It never
resets or rewrites the file. To recover: fix the file by hand, or restore a backup, or move it aside (`mv data/custom_components.json
data/custom_components.json.broken`) to start with an empty store and re-register what you need.

The catalogue version stores (`data/catalog_versions.<catalog>.json`) are stricter still: a published version is never regenerated, so a
file that is malformed, whose stored document does not match its `sha256`, or that repeats a version stops startup and must be restored from a backup.

### Back up and restore

Stop the service (or accept a point-in-time copy), then:

```bash
cp data/custom_components.json backups/custom_components-$(date +%F).json     # back up
cp backups/custom_components-2026-11-27.json data/custom_components.json     # restore, then restart the service
```

### Limitations of the file store

Intended for **one service instance**. Writes are atomic on disk and serialised within one process, but there is no cross-process
or distributed locking: two instances sharing a file can overwrite each other's changes. Other instances do not see changes until
restart. No audit trail (component revisions are kept, but who changed what is not), no authentication on the write endpoints (anyone who can reach the API can register or delete),
and the whole file is rewritten on every change. Fine for a POC or a single-node tool; not a shared multi-writer store.

### Migrating to a database later

All persistence is behind `CustomComponentStore` (`load_state()` / `save_state(state)`, plus `load()` / `save(definitions)`, in `app/catalog/store.py`); `CatalogService` only
calls those two methods and the registry never sees the file. To move to a database, implement the same two methods against a table
(one row per definition, `name` unique, the definition as JSON/JSONB), add a one-off script that reads `custom_components.json` and
inserts the rows, and switch `CatalogService.default` to the new store. For several instances replace `save(all)` with per-row
insert/delete so concurrent writers do not clobber each other, and rebuild the catalog from the database on change.

## What validation covers

Per component: unknown component (with suggestion), required/unsupported properties, types and enums, id format
(UAX #31), data-binding paths, function calls and arguments, actions.
Per surface (payloads): `createSurface` before updates, duplicate/deleted surfaces, root present, dangling child/template
references, orphan components, cycles, duplicate ids, `updateDataModel` path and value, catalogId match.
Built on the official `a2ui-core` SDK (schemas, `ComponentModel` reference extraction, path/identifier rules, `PayloadValidator`,
`MessageProcessor` as a final backstop); the service adds collect-all reporting with component/surface ids.

## Layout

```
backend/app/
  main.py                    app factory, OpenAPI metadata
  api/errors.py              uniform error responses
  api/routes/catalog.py      the endpoints, defined once and mounted as /catalogs/{catalog}/... and legacy /catalog/...
  api/routes/versions.py     catalogue versions: publish, list, get, version-specific read/validate, deprecate (scoped form only)
  api/routes/lifecycle.py    component drafts, publish, deprecate, history (scoped form only)
  api/routes/deps.py         shared route dependencies and OpenAPI error helpers
  catalog/config.py          CatalogConfig: one catalog's id, version, flags, store file name
  catalog/hub.py             CatalogHub: the catalogs by slug, each an independent CatalogService
  catalogs/arka/             the ARKA catalog: contract/ (ARKA's JSON, verbatim), metadata.py, __init__.py
  catalog/models.py          ComponentDefinition + API models
  catalog/registry.py        central registry (no component knowledge)
  catalog/builder.py         registry -> catalog JSON + instructions
  catalog/validator.py       component and payload validation
  catalog/surface.py         whole-surface checks (lifecycle, root, references, reachability)
  catalog/service.py         wires the above; rebuilds on change; register/delete API components
  catalog/store.py           file-backed JSON store, format 2 (components, drafts, history); atomic writes, corruption handling
  catalog/versions.py        immutable catalogue versions and their store (catalog_versions.<slug>.json)
  catalog/hashing.py         the catalogue hash (canonical JSON + sha256), equal to ARKA's hashCatalogue
  catalog/semver.py          SemVer parser and comparator
  catalog/definitions.py     turns a POST body into a safe definition; dry-run in the catalog
  catalog/schema_helpers.py  helpers referencing official common_types
  catalog/standard/          official Basic Catalog loaded from a2ui-core (+ presentation metadata)
  catalog/custom/<name>/     one package per custom component (KpiCard, RevenueChart, DataTable)
backend/tests/               unit, API-integration, consumer-flow, live-server, multi-catalog and ARKA tests
backend/tests/fixtures/arka  ARKA message sets (verbatim), tests/golden = the generic catalog as it was before catalogs existed
```

## Known limits (details in the implementation report)

- A2UI v1.0 is a release candidate upstream; the service is pinned to `a2ui-core` 0.7.x. Full upstream conformance is **not** claimed or verified.
- Custom components are validated against their schemas only; no frontend renders them here (`renderer.frameworks` is empty).
- Component composition rules, depth limits and similar SDK-internal checks run only as a backstop and are reported once nothing else fails.
- Registry metadata lives under the non-protocol key `x-catalogService`; the catalog inlines the basic components rather than extending them by `$ref`.
- File-backed single-instance persistence (see above), with no multi-writer safety. Authentication is optional and off by default, and CORS is off unless `CATALOG_CORS_ORIGINS` is set (see Production below). Renderer metadata is not executed or verified.
