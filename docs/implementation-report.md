# Implementation Report: A2UI Catalog Service, Milestone 1

Date: 2026-11-27. Location: `~/Developer/a2ui-catalog-service`. Status labels: Implemented / Tested / Not verified.

## 1. Summary

A standalone FastAPI service that registers A2UI v1.0 components (18 official standard + 3 custom), generates the
catalog JSON from the registry, exposes six REST endpoints, and validates components and payloads.
No LLM, database, auth or deployment. No other repository was modified (the existing `a2ui-learning-poc` was only read).

## 2. Spec and SDK inspection

| Question | Finding |
|---|---|
| Official v1.0 catalog format | JSON Schema 2020-12 document with `catalogId`, `protocolVersion`, `instructions`, `components`, `functions`, `$defs`. Fetched from `a2ui.org/specification/v1_0/catalogs/basic/catalog.json`. |
| Python SDK | `a2ui-agent-sdk` (0.12.1) on PyPI depends on `a2ui-core` (0.7.1), which bundles the v1.0 Basic Catalog, common types, agent-to-renderer schema, `Catalog.from_json`, `PayloadValidator`, `SchemaValidator`. |
| Reuse decision | Depend on `a2ui-core` only; read standard components from `BasicCatalog("1.0")`. |
| Fidelity check | SDK catalog vs published a2ui.org JSON: components, functions, `$defs`, instructions equal, ignoring string-list (enum) ordering. |
| Not used | The older copy of the catalog inside `a2ui-learning-poc` (different size from upstream; not relied on). |

## 3. Architecture (all under `backend/app/`)

| File | Responsibility |
|---|---|
| `catalog/models.py` | `ComponentDefinition` (name, description, schema, category, tags, examples, version, kind, renderer), API models. Derives required/optional properties from the schema. |
| `catalog/registry.py` | Central registry: register, duplicate rejection, get, filter, `revision` counter. No component knowledge. |
| `catalog/standard/` | Loads official components from the SDK; `metadata.py` holds only category/tags/examples. |
| `catalog/custom/<name>/` | KpiCard, RevenueChart, DataTable. `discover()` auto-registers any sub-package exporting `DEFINITION`. |
| `catalog/schema_helpers.py` | Builds component schemas referencing official `common_types.json`. |
| `catalog/builder.py` | Generates catalog JSON and LLM instructions from the registry. |
| `catalog/validator.py` | Component and payload validation. |
| `catalog/service.py` | Wires the above; rebuilds catalog and validator when the registry revision changes. |
| `api/routes/catalog.py`, `main.py`, `core/config.py` | Routes, app factory, settings (`CATALOG_*` env vars). |

## 4. Requirement coverage

| Requirement | Result |
|---|---|
| Registry, no hardcoded lists | Implemented. Names come from the SDK and from discovery. |
| Component definition fields | Implemented, including renderer id and compatibility metadata. |
| Standard components reused, unmodified | Implemented and Tested (schemas asserted equal to the SDK's). |
| Custom registration without editing the registry | Implemented and Tested (folder drop-in, and runtime `register()`). |
| Catalog builder, no duplicate JSON | Implemented. `docs/generated-catalog.json` is a sample, not a source. |
| 6 REST endpoints | Implemented. All called against a running server. |
| Validation: unknown, unsupported, required, types, messages | Implemented and Tested. |
| Tests | 44 passing (registry, duplicates, schema generation, API, invalid input, protocol compatibility). |

## 5. Endpoints (verified against a running server on port 8765)

- `GET /api/v1/catalog`: 21 components, generated catalog JSON.
- `GET /api/v1/catalog/components`: filters `kind`, `category`, `tag`, `q`; invalid `kind` returns 422.
- `GET /api/v1/catalog/components/{name}`: detail, schema, examples; unknown name returns 404 listing available names.
- `GET /api/v1/catalog/schema`: bundle of catalog, common types, agent-to-renderer schema.
- `GET /api/v1/catalog/instructions`: plain text, official guidance plus generated per-component usage.
- `POST /api/v1/catalog/validate`: exactly one of `component` or `payload`.

## 6. Findings during implementation

1. `PayloadValidator.validate_component` accepts unsupported properties, even on official `Text`. Only the full message envelope rejects them, so the validator runs the envelope composition per component, then `PayloadValidator` for function calls.
2. Setting `unevaluatedProperties: false` inside a custom component schema breaks the envelope `id` property. Official components omit it; custom ones now do too.
3. v1.0 data binding is `{"@path": ...}` (not `path`), and component ids must be UAX #31 identifiers (no hyphens). My first-draft examples broke both; the example-validation test caught it.
4. `unevaluatedProperties` flags valid properties when a sibling subschema fails, so unsupported-property errors are shown only when nothing else is wrong on that component.

## 7. Known compatibility gaps and limits

- A2UI v1.0 is a release candidate upstream; `a2ui-core` 0.7.x may change.
- The generated catalog inlines the basic components rather than extending the official catalog by `$ref`. Not attempted.
- Registry metadata is in the non-protocol key `x-catalogService`.
- Payload validation does not check missing root, orphan components, dangling child references or data-model contents.
- Custom components are checked against schemas only. No frontend renderer exists here, so rendering is Not verified and `renderer.frameworks` is empty.
- Examples are validated against the catalog, not against any renderer.
- Tests emit one deprecation warning (Starlette suggests `httpx2` for its test client).

## 8. Housekeeping

- Dependencies pinned in `backend/requirements.txt` (top-level in `requirements.in`). Python 3.12 venv at `backend/.venv` (git-ignored).
- `git init` was run in the project; nothing is committed.
- Decisions are in `docs/decision-log.md`; setup and API examples in `README.md`.

## 9. Suggested next steps (Proposed, not approved)

- Add surface-level checks (root, orphans, dangling references) using the SDK's topology validators.
- Try extending the official catalog by reference instead of inlining.
- Build a small renderer for the three custom components to verify them end to end.
- Feed `/instructions` and `/schema` to an LLM agent in a later milestone.
