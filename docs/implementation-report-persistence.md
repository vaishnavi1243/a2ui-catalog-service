# Implementation Report: Persistent Custom Component Registration

Scope delivered: create, inspect and delete custom components through REST (and Swagger UI), persisted to a JSON file and
reloaded at startup. No database, LLM, renderer or other-repository changes. Standard component definitions are unchanged.

## 1. Architecture changes

| Change | Where |
|---|---|
| `ComponentSource` (`standard` / `developer` / `api`) added next to `kind`; derived from `kind` when omitted, so existing developer and standard definitions are unchanged | `catalog/models.py` |
| One definition model for all sources; `ComponentCreate` is input-only (extra fields forbidden, so callers cannot set `kind`, `source` or paths) | `catalog/models.py` |
| `CustomComponentStore`: `load()` / `save()`, atomic write (temp file, fsync, `os.replace`), corruption detection, empty store auto-created | `catalog/store.py` (new) |
| `build_definition` (normalise and safety-check) and `verify_in_catalog` (dry-run catalog build and example validation) | `catalog/definitions.py` (new) |
| `CatalogService`: loads the store at startup, `register_api_component`, `delete_api_component`, one lock, write-store-then-mutate-registry | `catalog/service.py` |
| Registry: `RLock`, `unregister()`, `source` filter; revision mechanism kept (+1 per successful change, unchanged on failure) | `catalog/registry.py` |
| Service loads in the FastAPI lifespan (no side effects on import); corrupted store stops startup | `main.py` |
| `data_dir` setting (`CATALOG_DATA_DIR`, default `<project root>/data`); `data/` git-ignored | `core/config.py`, `.gitignore` |
| Error codes and OpenAPI for the new endpoints; `source` on summaries, in `x-catalogService`, and as a list filter | `api/routes/catalog.py`, `api/errors.py`, `catalog/builder.py` |

## 2. New endpoints

| Endpoint | Success | Failures |
|---|---|---|
| `POST /api/v1/catalog/components` | 201 + component + `Location` | 409 `component_exists`, 422 `invalid_component_definition` or `invalid_request`, 500 `persistence_error` |
| `DELETE /api/v1/catalog/components/{name}` | 204 | 403 `component_read_only` (standard or developer-defined), 404 `component_not_found`, 500 `persistence_error` |
| `GET /api/v1/catalog/components?source=api` | filter added | |

## 3. Example Swagger registration request

Pre-filled in Swagger UI as the default example (`POST /api/v1/catalog/components`):

```json
{
  "name": "StatusCard",
  "description": "A card showing the health of a service or process: a title, a status level and an optional message.",
  "category": "data-display",
  "tags": ["status", "health", "card"],
  "version": "1.0.0",
  "schema": {
    "description": "A card showing the health of a service or process.",
    "properties": {
      "title": {"$ref": "common_types.json#/$defs/DynamicString", "description": "Card heading."},
      "status": {"type": "string", "enum": ["ok", "warning", "error", "unknown"], "description": "Health level."},
      "message": {"$ref": "common_types.json#/$defs/DynamicString", "description": "Optional detail text."},
      "onSelect": {"$ref": "common_types.json#/$defs/Action", "description": "Optional action when the card is selected."}
    },
    "required": ["title", "status"]
  },
  "examples": [
    {"title": "Healthy service", "description": "Static values.",
     "component": {"id": "apiStatus", "component": "StatusCard", "title": "API", "status": "ok", "message": "All systems normal"}},
    {"title": "With an action",
     "component": {"id": "dbStatus", "component": "StatusCard", "title": {"@path": "/db/name"}, "status": "warning",
                   "onSelect": {"event": {"name": "openDbDetails"}}}}
  ],
  "renderer": {"renderer_id": "custom.status-card", "frameworks": ["react"], "min_renderer_version": "1.0.0"}
}
```

Responses: `201` with the registered component (`"source": "api"`, `required_properties: ["status","title"]`, full generated `schema`);
`409` `{"detail":"Component 'StatusCard' already exists (api); choose another name.","code":"component_exists"}`;
`422` `{"detail":["schema.properties.id: 'id' is reserved ...", "schema.properties.x.$ref: $ref 'http://evil/x' is not allowed ...", ...],"code":"invalid_component_definition"}`.

## 4. Persistence file example

`data/custom_components.json` after registering StatusCard (abridged; the live file was inspected during verification):

```json
{
  "format_version": 1,
  "components": [
    {
      "name": "StatusCard",
      "description": "A card showing the health of a service or process: ...",
      "schema": {"type": "object", "description": "...", "properties": {"component": {"const": "StatusCard"}, "title": {"$ref": "common_types.json#/$defs/DynamicString", "description": "Card heading."}, "...": "..."},
                 "required": ["component", "title", "status"]},
      "category": "data-display", "tags": ["status", "health", "card"], "version": "1.0.0",
      "examples": ["..."],
      "renderer": {"renderer_id": "custom.status-card", "frameworks": ["react"], "min_renderer_version": "1.0.0"}
    }
  ]
}
```

An empty store is `{"format_version": 1, "components": []}`. The file is created with mode `0600`.

## 5. Restart test results (real uvicorn process, real `data/` directory)

| Step | Observed |
|---|---|
| Start with no `data/` | Directory and empty store created; 21 components, 0 api |
| `POST` StatusCard | `201`, `Location: /api/v1/catalog/components/StatusCard` |
| Duplicate `POST` | `409 component_exists` |
| Immediately after | `GET /components` 22 total (1 api); `/components/StatusCard`, `/catalog`, `/schema`, `/instructions` all contain it; `/validate` rejects `status: "fine"` with `invalid_enum_value` |
| Kill process, start again | StatusCard still present; `/validate` accepts a valid StatusCard |
| `DELETE` Text / KpiCard / Nope | `403` / `403` / `404` |
| `DELETE` StatusCard | `204`; gone from list, detail (404) and file |
| Kill process, start again | StatusCard still gone |
| Corrupted file (`{"format_version": 1, "components": [ {broken`) | uvicorn exited by itself with code 3 and `StoreCorruptedError ... is not valid JSON ...`; nothing listening; file byte-identical afterwards; restored from backup |
| Swagger UI | `/docs` renders the endpoint with the example; **Execute** in the browser registered StatusCard (confirmed server-side and in the file), then deleted via curl |

## 6. Test results

`pytest`: **187 passed** (111 existing, 76 new in `tests/test_component_registration.py`). The tests run against a per-test temporary
data directory and never touch the real `data/` directory (checked). New tests cover: registration, persistence, immediate availability on
all five GET endpoints and `/validate`, restart (new service from the same directory), deletion and its persistence, duplicates across
all three sources, standard and developer deletion rejection, 18 invalid-definition cases plus request-shape cases (nothing persisted,
revision unchanged), 8 malformed-file variants, duplicate and colliding names in the file, missing file and directory, failed writes
(register and delete, temp file cleaned up, recovery afterwards), serialisation failure, atomic-replace spy, concurrency (16 racers on one
name gives exactly one 201; 20 distinct names all persist and reload; register/delete churn with concurrent readers), revision and
cache refresh, and the OpenAPI documentation of the new endpoints.
One earlier assertion was generalised (every operation must have a 2xx response instead of 200) because `201`/`204` are legitimate.

## 7. Limitations and unverified items

Tested: everything listed above.

Not verified or not provided:
- **Single instance only.** No cross-process locking. Several uvicorn workers or instances sharing the file can overwrite each other's changes, and other instances do not see changes until restart. Not tested with more than one process.
- Concurrency was tested with threads inside one process (the supported model). 
- Disk-full and I/O errors were simulated by making `os.replace` fail, not on a full disk. Durability across power loss (fsync behaviour) was not tested. Behaviour on Windows was not tested.
- No authentication: anyone who can reach the API can register or delete.
- No history, audit log, update (PUT) or rename; to change a component, delete and register again (consumers see it vanish briefly).
- Every change rewrites the whole file and rebuilds the catalog; performance with very large stores was not measured.
- Renderer metadata is stored and shown, never executed or checked against any real frontend; no renderer exists here.
- The `$ref` allow-list, size and depth limits (50 KB, 20 levels) and the reserved-name list are service policy, not protocol rules.
- Full A2UI conformance of generated catalogs with API components is not claimed; they are checked by loading them through the SDK and validating their own examples.
- A DELETE through Swagger UI was not clicked (DELETE was verified with curl and tests).
