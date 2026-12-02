# Consuming the Catalog API

The service is a plain JSON-over-HTTP API. Any language with an HTTP client can use it. Authentication is optional
(API keys, see below; off by default), no SDK required. Interactive docs and the machine-readable contract are served by the service itself:

| URL | What |
|---|---|
| `/docs` | Swagger UI with request/response examples |
| `/redoc` | ReDoc |
| `/openapi.json` | OpenAPI 3.1 contract (generate a client from this) |
| `/health` | Liveness: `{"status":"ok"}` |
| `/ready` | Readiness: 200, or 503 with the reasons |

Base path: `/api/v1/catalog`. Run it with `uvicorn app.main:app --port 8000` (see the README).
There is no CORS configuration: call it from a backend, or put a proxy in front for browsers.
Use `/api/v1/catalog` without a trailing slash (with one, the server answers `307` and some clients, e.g. an `httpx.Client(base_url=...)` calling `get("")`, do not follow it).

## Endpoints

| Method and path | Returns |
|---|---|
| `GET /api/v1/catalog` | The A2UI v1.0 catalog document (give it to your agent/renderer) |
| `GET /api/v1/catalog/components?kind=&category=&tag=&q=` | Component summaries, filterable |
| `GET /api/v1/catalog/components/{name}` | Definition, JSON Schema, required/optional properties, examples |
| `GET /api/v1/catalog/schema` | Bundle: catalog + common types + agent-to-renderer schema |
| `GET /api/v1/catalog/instructions` | Plain-text, LLM-friendly usage instructions |
| `POST /api/v1/catalog/validate` | Validate one component or an A2UI payload |
| `POST /api/v1/catalog/components` | Register a custom component (persisted; 201, 409, 422, 500) |
| `DELETE /api/v1/catalog/components/{name}` | Delete an API-registered component (204, 403, 404, 500) |

### Pinning a catalogue version (explicit form `/api/v1/catalogs/{catalog}/...`)

| Method and path | Returns |
|---|---|
| `POST /versions` | Freeze the live catalogue as an immutable SemVer version with its sha256 (201; 200 if identical; 409 `catalog_version_immutable`) |
| `GET /versions` | Versions in SemVer order, with `latest` |
| `GET /versions/{version}` | The frozen document, `sha256`, status; headers `X-Catalog-Id`, `X-Catalog-Version`, `X-Catalog-Sha256` |
| `GET /versions/{version}/components`, `/components/{name}`, `/schema`, `/instructions` | The live routes' shapes, from the snapshot |
| `POST /versions/{version}/validate` | Validate against the snapshot |
| `POST /versions/{version}/deprecate` | Mark a version deprecated (still retrievable and valid) |
| `POST/GET/PUT/DELETE /drafts[/{name}]`, `POST /drafts/{name}/publish` | Component drafts and their publication |
| `POST /components/{name}/deprecate`, `GET /components/{name}/history`, `GET /components/{name}/versions/{version}` | Deprecation and immutable revisions |

A consumer that pins a catalogue records `(catalogId, version, sha256)` and later fetches `GET /versions/{version}`; the document's
sha256 is the hash of `json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)` (see
[versioning.md](versioning.md) for the exact rule and its limits) and the same value is in `X-Catalog-Sha256`. Verify the hash on your side,
and treat a different `sha256` for a version you pinned as an error: a published version never changes.

```bash
C=http://127.0.0.1:8000/api/v1/catalogs/arka
curl -s -D - -o /dev/null $C/versions/1.3.0 | grep -i x-catalog      # X-Catalog-Id / -Version / -Sha256
curl -s $C/versions/1.3.0/instructions                               # the instructions of exactly that version
curl -s -X POST $C/versions/1.3.0/validate -H 'content-type: application/json' -d @request.json
```

## Typical integration

1. **Startup:** `GET /catalog`. Cache the document; `catalogId` is what your `createSurface` messages must carry.
2. **Prompting (your application's job):** `GET /catalog/instructions` and/or `/components/{name}` and put the text
   in your prompt. The service does not call any LLM.
3. **Before sending UI to a renderer:** `POST /catalog/validate` with the generated messages; if `valid` is false,
   feed `errors` back to the generator or reject the payload.

### Python

```python
import httpx

BASE = "http://127.0.0.1:8000/api/v1/catalog"
api = httpx.Client(base_url=BASE)
catalog = httpx.get(BASE).json()          # no trailing slash: "/api/v1/catalog/" answers 307
payload = [
    {"version": "1.0", "createSurface": {"surfaceId": "dash", "catalogId": catalog["catalogId"]}},
    {"version": "1.0", "updateComponents": {"surfaceId": "dash", "components": [
        {"id": "root", "component": "Column", "children": ["kpi"]},
        {"id": "kpi", "component": "KpiCard", "label": "Revenue", "value": "$1.2M"},
    ]}},
]
result = api.post("/validate", json={"payload": payload}).json()
if not result["valid"]:
    for e in result["errors"]:
        print(e["code"], e["component_id"], e["path"], e["message"])
```

### curl

```bash
B=http://127.0.0.1:8000/api/v1/catalog
curl -s $B/components?kind=custom
curl -s -X POST $B/validate -H 'content-type: application/json' \
  -d '{"component":{"id":"k","component":"KpiCard","label":"Rev","value":"$1M","color":"red"}}'
```

### JavaScript (fetch)

```js
const res = await fetch("http://127.0.0.1:8000/api/v1/catalog/validate", {
  method: "POST",
  headers: { "content-type": "application/json" },
  body: JSON.stringify({ component: { id: "k", component: "KpiCard", label: "Rev", value: "$1M" } }),
});
const { valid, errors } = await res.json();
```

## Validation request and response

`POST /validate` body: exactly one of

* `component`: one component object (`id`, `component`, properties).
* `payload`: an A2UI v1.0 message or a list of messages, validated as a complete description of every surface it
  touches. Add `"partial": true` for a fragment of a surface that already exists elsewhere.

Response is always HTTP 200 for well-formed requests:

```json
{
  "valid": false,
  "checked_components": 2,
  "errors": [
    {
      "code": "dangling_reference",
      "message": "Component 'root' references 'ghost' in 'children[0]', but no component has that id.",
      "path": "/1/updateComponents/components/0/children/0",
      "component_id": "root",
      "surface_id": "dash",
      "reference": "ghost"
    }
  ]
}
```

`path` is a JSON-Pointer-style location in the request body (`/<message index>/...` for a list payload, relative to
the component for a `component` request). `component_id`, `surface_id` and `reference` are `null` when not applicable.
All problems are reported together, not just the first.

### Error codes

| Code | Meaning |
|---|---|
| `unknown_component` | Component name not in the catalog (with "did you mean") |
| `missing_required_property`, `unsupported_property`, `type_mismatch`, `invalid_enum_value`, `invalid_value` | Component property errors against the catalog schema |
| `invalid_component_id` | Id is not a valid UAX #31 identifier (no hyphens or spaces) |
| `duplicate_id` | Same id twice within one message (re-sending an id in a later message is an update, not an error) |
| `missing_root` | Surface has components but none with id `root` |
| `dangling_reference` | A child/template/`child`/tab reference points at a nonexistent component |
| `orphan_component` | Component not reachable from `root` |
| `self_reference`, `circular_reference` | Component graph cycle |
| `invalid_data_binding_path` | `@path`/`path` is not a valid JSON Pointer |
| `invalid_data_model_path` | `updateDataModel.path` is not a valid JSON Pointer |
| `unrecognized_function`, plus argument errors | Function call names a function not in the catalog, or has bad arguments |
| `invalid_action` | `action` is not exactly one of `event` (with `name`) or `functionCall` |
| `unknown_surface`, `duplicate_surface` | Message targets a surface never created / created twice (not in `partial` mode for unknown) |
| `invalid_version`, `invalid_message`, `unknown_message`, `catalog_mismatch`, `invalid_payload` | Envelope-level problems |
| `sdk_*` | Residual error from the official SDK's own whole-surface check (reported only when nothing above fired) |

New error codes (versioning and lifecycle): `catalog_version_immutable` (409, body adds `existing_sha256` and `offered_sha256`),
`catalog_version_not_found` (404), `catalog_version_already_deprecated` (409), `invalid_catalog_version` (422), `draft_not_found` (404),
`draft_exists` (409), `draft_name_mismatch` (422), `component_version_immutable` (409), `component_version_not_higher` (409),
`component_already_deprecated` (409), `invalid_replacement` (422), `component_version_not_found` (404). `component_read_only` (403) now
also covers deprecation; `persistence_error` (500) covers every write.

### Non-2xx responses

Every non-2xx body is `{"detail": ..., "code": "..."}`:

| Status | `code` | When |
|---|---|---|
| 404 | `component_not_found` (adds `available: [...]`) | Unknown component name (GET or DELETE) |
| 404 | `not_found` | Unknown route |
| 405 | `method_not_allowed` | Wrong method |
| 403 | `component_read_only` | Deleting a standard or developer-defined component |
| 409 | `component_exists` | Registering a name that is already used |
| 422 | `invalid_component_definition` (`detail` is a list of every problem) | Unacceptable component definition |
| 500 | `persistence_error` | The store file could not be written; nothing was changed |
| 422 | `invalid_request` (`detail` is a list) | Bad query parameter or body shape (e.g. both/neither of `component`, `payload`) |

## Authentication, ETag and pinned snapshots

### Sending a key

When the operator enables authentication (`CATALOG_AUTH_MODE=writes` or `all`), send a key with every request that needs one:

```bash
curl -H "Authorization: Bearer $CATALOG_API_KEY" $A/catalogs/arka/versions          # or:  -H "X-API-Key: $CATALOG_API_KEY"
```

| Mode | Needs a key |
|---|---|
| `disabled` (default) | nothing |
| `writes` | drafts, publish, deprecate, `POST/DELETE /components` (reads and `validate` are open) |
| `all` | everything except `/health` and `/ready` |

Roles are cumulative: `reader` (GET, validate) < `author` (+ drafts) < `publisher` (+ publish, deprecate, register, delete) < `admin` (+ `/metrics`, `GET /api/v1/audit`).
`401 unauthenticated` (no or unknown key, with `WWW-Authenticate: Bearer`) and `403 forbidden` (the body has `required_role`). A client that only reads
should hold a `reader` key; keep `publisher`/`admin` keys in CI secrets, never in a browser or a mobile app. Read the key from an environment variable or a secret store, never log it.
An application that is configured without a key keeps working against a service with authentication disabled.

New error codes: `unauthenticated` (401), `forbidden` (403), `payload_too_large` (413), `rate_limited` (429, honour `Retry-After`), `audit_unavailable` (500, the write was **not** executed, retry later),
`internal_error` (500), `store_corrupted` (500), `store_unavailable` (503). These bodies also carry `request_id`. Every response has `X-Request-ID` (send your own to correlate: 1-128 characters of `A-Za-z0-9._-`;
quote it when you report a problem). If a successful write response has `X-Audit-Incomplete: true` the change is committed but its final audit record could not be written: tell the operator.

### ETag and caching

`GET` responses have a strong `ETag`; send it back as `If-None-Match` and a `304` (no body) tells you nothing changed:

```bash
curl -si $C/versions/1.3.0/schema | grep -i '^etag\|^cache-control'     # etag: "<snapshot sha256>"   cache-control: public, max-age=31536000, immutable
curl -si -H 'If-None-Match: "<etag>"' $C/versions/1.3.0/schema          # HTTP/1.1 304 Not Modified
```

* **Live** resources (`GET /catalogs/{c}`, components, schema, instructions, lists): `Cache-Control: no-cache`, so a cache must revalidate; an unchanged catalogue costs a 304.
  For the live catalogue document the ETag is the quoted `X-Catalog-Sha256`.
* **Version snapshot** resources (`/versions/{v}/components`, `/components/{name}`, `/schema`, `/instructions`): the ETag is the snapshot's quoted sha256 and they are `immutable` for a year;
  fetch once, keep forever. The version *record* (`/versions/{v}`) revalidates, because its `status` can change once, to `deprecated` (then its ETag becomes `"<sha256>-deprecated"`).
* Errors, writes and `validate` are `no-store`. With authentication on, responses carry `Vary: Authorization, X-API-Key`.

### Offline and pinned snapshots (recommended for production consumers)

1. Pin what you validated against: the catalogue `slug`, `version` and `sha256` (from `GET .../versions/{v}` or the `X-Catalog-Sha256` header).
2. Fetch `.../versions/{v}/schema` (or the version document) once and store it with its sha256. Re-compute the hash of the document locally (rules in [versioning.md](versioning.md)) and compare;
   a mismatch means a corrupted copy. A published version never changes, so the copy never goes stale.
3. At run time prefer your stored snapshot; use the service only to discover newer versions (`GET .../versions`, `latest`) and to check for deprecation (`status`).
4. If the service is unreachable or answers 5xx/429, keep using the pinned snapshot and retry with backoff; never treat an error body as a catalogue. `/ready` 503 means the instance should not be used yet.
5. Validate against the same version your agent was prompted with (`.../versions/{v}/validate`), not the moving live catalogue.

## Configuration

Environment variables (prefix `CATALOG_`): `CATALOG_CATALOG_ID`, `CATALOG_CATALOG_TITLE`, `CATALOG_CATALOG_DESCRIPTION`,
`CATALOG_CATALOG_VERSION`. Set `CATALOG_CATALOG_ID` to a URI you own before sharing the catalog with other systems.
Operators: every setting (authentication, audit, caching, limits, CORS) is in [operations.md](operations.md).


## Choosing a catalog

The service serves several catalogs (`GET /api/v1/catalogs`). Address one explicitly with `/api/v1/catalogs/{catalog}/...`
(`default`, `arka`); the paths in this guide without `/catalogs/{catalog}` (`/api/v1/catalog/...`) are the same operations on
`default`. Responses include `X-Catalog-Slug`, `X-Catalog-Id` and `X-Catalog-Version`. An unknown slug is
`404` `{"detail": "Unknown catalog 'x'. Available: default, arka", "code": "catalog_not_found", "available": [...]}`.
A `createSurface.catalogId` must equal the selected catalog's `catalogId`, otherwise validation reports `catalog_mismatch`.
See [arka-catalog.md](arka-catalog.md) for the ARKA catalog.
