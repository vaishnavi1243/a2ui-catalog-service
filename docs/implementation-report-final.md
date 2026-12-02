# Final Implementation Report: Catalog API

Scope delivered: the REST API only. No LLM, agent, chat UI, React renderer, database, ARKA integration or deployment infrastructure.
Registry architecture unchanged. Other repositories untouched.

## Verified (evidence in this session)

| Item | Evidence |
|---|---|
| Service starts and serves | `uvicorn app.main:app` started three times; `/health` 200 |
| All six endpoints work | Called over real HTTP: `/catalog` 200 json 44.8 KB, `/components` 21 items, `?kind=custom` 3, `/components/KpiCard` 200, `/schema` 200, `/instructions` 200 `text/plain` |
| Automated tests | **111 passed** (was 44): unit, API integration (TestClient), consumer-flow, OpenAPI contract, and a live-server test that spawns uvicorn and uses `httpx` over a socket |
| Standard + custom discoverable | 18 standard + 3 custom listed/filterable; runtime-registered component appears in `/components`, `/catalog`, `/schema`, `/instructions` and validates (test) |
| Catalog/schema generated from registry | Builder output only; standard schemas asserted identical to SDK `BasicCatalog("1.0")`, which was compared to the published a2ui.org JSON in milestone 1 |
| Structured errors | Every validation error has `code`, `message`, `path`, `component_id`, `surface_id`, `reference`; non-2xx bodies `{detail, code}` (404/405/422 tested over HTTP) |
| OpenAPI | `/openapi.json` (3.1.0): every operation has summary, tags, description, 200 + documented error responses; validate has 4 request examples; schemas for errors/results; test asserts it |
| Docs snippets | Python consumer snippet and `CATALOG_CATALOG_ID` env override run against a live server. This caught a broken snippet (307 on trailing slash), now fixed and documented |

## Files changed or added

Code: `app/main.py`, `app/api/errors.py` (new), `app/api/routes/catalog.py`, `app/catalog/models.py`,
`app/catalog/validator.py`, `app/catalog/surface.py` (new).
Tests (new): `test_surface_validation.py` (50 incl. parametrised), `test_api_integration.py`, `test_live_server.py`. Existing 44 tests unchanged and passing.
Docs: `README.md` (rewritten), `docs/consuming-the-api.md`, `docs/adding-components.md`, `docs/versioning.md` (new),
`docs/decision-log.md` (entries 14-24), this report.
Also: `docs/generated-catalog.json` (sample from milestone 1, still current).

## Validation: SDK reuse and additions

Reused from `a2ui-core`: catalog + schemas, `SchemaValidator`, `PayloadValidator` (function calls), `ComponentModel.get_child_references`
(reference extraction), `RELAXED_PATH_PATTERN`, `is_valid_uax31_identifier`, `MessageProcessor` and `validate_topology` (backstop).
SDK helpers fail on the first problem without structured ids, so `surface.py` walks the same graph and reports all problems.
Added checks (each with positive and negative tests): createSurface-before-update, duplicate/deleted surface, missing root,
dangling child/template/`child`/tab references (incl. custom components declaring `ChildList`/`ComponentId`), orphans, self-reference
and cycles, duplicate ids, invalid ids, invalid binding paths (all reported), `updateDataModel` path/value, unknown function with
available names, function argument errors, invalid actions, multiple simultaneous errors, `partial` mode.

## Not verified / limits

- **No claim of full A2UI conformance.** No upstream conformance suite was run. A2UI v1.0 is a release candidate; behaviour is pinned to `a2ui-core` 0.7.x only.
- The SDK backstop (composition constraints, depth limits, metadata, cross-catalog function calls) was only exercised on valid payloads, plus a mapping unit test. I did not find or build inputs that trigger a real backstop error, so its behaviour on those is untested.
- Function context rules (for example where `@index` is allowed) and return-type compatibility were not specifically tested.
- Binding paths pointing at absent data-model values are not errors (protocol does not require them). There is no schema for the data model itself.
- The `path` check mirrors the SDK and flags any `path` key with a non-pointer string, including inside custom literal data (decision 18).
- Messages other than the four surface messages (e.g. renderer function calls) get envelope checks only.
- `partial` mode is a catalog-service policy, not a protocol feature; strict-by-default is also a policy.
- Unsupported-property errors appear only when a component has no other errors (SDK `unevaluatedProperties` limitation).
- Custom components are checked against their schemas only; no frontend renders them. `renderer.frameworks` is empty. Examples are validated, not rendered.
- JavaScript `fetch` and curl snippets in the docs were not executed in this milestone (the curl shapes were run in milestone 1).
- In-memory only, no auth, no CORS, registry not thread-safe, no REST registration endpoint. `GET /api/v1/catalog/` (trailing slash) answers 307.
- Tests emit a Starlette deprecation warning about `httpx` (suggests `httpx2`); harmless.
- A server started before these changes keeps the old code (no `--reload`); restart it.

## Example: valid request and response

`POST /api/v1/catalog/validate` with `createSurface` + `updateComponents` (Column root, KpiCard, DataTable):

```json
{"valid":true,"errors":[],"checked_components":3}
```

## Example: invalid request and response (abridged)

Payload with `label: 5`, a bad binding `bad~`, a reference to `ghost` and an unreferenced `lonely`:

```json
{"valid": false, "checked_components": 3, "errors": [
 {"code":"invalid_data_binding_path","path":"/1/updateComponents/components/1/value/@path","component_id":"kpi","surface_id":"dash","reference":null,"message":"KpiCard: invalid data binding path 'bad~'. ..."},
 {"code":"type_mismatch","path":"/1/updateComponents/components/1/label","component_id":"kpi","surface_id":"dash","reference":null,"message":"KpiCard: 5 is not of type 'string'"},
 {"code":"dangling_reference","path":"/1/updateComponents/components/0/children/1","component_id":"root","surface_id":"dash","reference":"ghost","message":"Component 'root' references 'ghost' in 'children[1]', but no component has that id."},
 {"code":"orphan_component","path":"/1/updateComponents/components/2","component_id":"lonely","surface_id":"dash","reference":null,"message":"Component 'lonely' is not reachable from 'root'. ..."}]}
```

## Error contract examples

`GET /api/v1/catalog/components/KpiCrad` -> 404 `{"detail":"Unknown component 'KpiCrad'. Available: ...","code":"component_not_found","available":[...]}`
`POST /api/v1/catalog/validate` with `{}` -> 422 `{"detail":[...],"code":"invalid_request"}`
