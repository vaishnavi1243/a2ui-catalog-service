# Architecture and service boundaries

The A2UI Catalog Service is a standalone, independently deployable REST service. It owns **component catalogues**: it stores component definitions, generates
A2UI v1.0 catalogue documents from them, freezes immutable versions, and validates components and A2UI payloads against a catalogue. It does nothing else:
no LLM calls, no rendering, no user accounts, no database.

```
 consumers (any number)                 A2UI Catalog Service                         state (one volume)
 ┌──────────────┐   HTTP/JSON    ┌──────────────────────────────────────┐   ┌────────────────────────────────┐
 │ ARKA         │ ─────────────▶ │ routes ─▶ ops middleware (auth, audit,│   │ custom_components[.slug].json  │
 │ other apps   │ ◀───────────── │ limits, ETag, metrics)                │   │ catalog_versions.<slug>.json   │
 │ CI, tooling  │                │ CatalogHub ─▶ CatalogService (per     │ ─▶│ audit.jsonl                    │
 └──────────────┘                │ catalogue): registry, builder,        │   └────────────────────────────────┘
                                 │ validator, version + component stores │
                                 └──────────────────────────────────────┘
```

## Responsibilities

| In scope | Out of scope |
|---|---|
| Component definitions (standard, developer-defined, API-registered), their lifecycle (`draft`, `published`, `deprecated`) | Rendering components (consumers own their renderers; the service never serves executable code) |
| Generating the catalogue JSON, LLM-facing instructions and schema bundle | Composing UI with an LLM |
| Immutable catalogue versions with a sha256, deprecation | Deciding which version a consumer uses (the consumer pins) |
| Validation of one component or a whole A2UI payload, with structured errors | Business logic of any consumer |
| API-key authentication with roles, audit log, metrics, readiness | Identity management, per-consumer tenancy, key issuance |

## Independence from consumers

* **No consumer code or runtime is imported.** The service depends on `a2ui-core` (the public A2UI SDK) and its own code. It calls no consumer, reads no consumer database, and is built and started without any consumer present.
* **Consumers are data, not code paths.** A consumer's catalogue is one `CatalogConfig` plus its component definitions (`app/catalogs/<name>/`). The hub serves any number of them side by side, each with its own id, registry and store file, so one component name can mean different things in different catalogues. A test builds a third, invented catalogue to prove nothing is special about `arka`.
* **The generic `default` catalogue is consumer-neutral** (asserted by a test: no consumer name appears in its document and no component has an owner).
* **Which catalogues a process serves is configuration:** `CATALOG_ENABLED_CATALOGS` (default `default,arka`). `default` alone gives a service with no consumer's catalogue at all.
* **The contract is the API.** Consumers pin a version and its sha256 (`GET /api/v1/catalogs/{c}/versions/{v}`, headers `X-Catalog-Sha256`), never "whatever is live". See [consuming-the-api.md](consuming-the-api.md) and [versioning.md](versioning.md).
* **Known coupling, documented:** the ARKA catalogue contract and its descriptive metadata are bundled as data in the image (`app/catalogs/arka/`), the hash routine follows the JavaScript `hashCatalogue` that ARKA uses (so both sides agree on one hash), and some tests read an ARKA checkout when `ARKA_ROOT` names one (skipped otherwise). Moving consumer catalogues out of the image (loading them from the data volume or a mounted directory) would remove the bundled-data coupling; that is an owner decision, see the audit's recommendation R1.

## Code map (`backend/app/`)

| Path | Role |
|---|---|
| `main.py`, `core/config.py` | App factory (lifespan loads the catalogues, so import has no side effects); validated `CATALOG_*` settings |
| `catalog/` | Registry, builder, validator, surface checks, stores, versions, hashing, lifecycle (framework-free domain code) |
| `catalogs/<name>/` | One folder per consumer catalogue: its contract file and metadata |
| `api/` | Routes, uniform error contract |
| `security/`, `ops/` | One operation table (method, path, minimum role), authentication, audit, rate limit, metrics, readiness, request ids, ETag |

## Runtime model and limits

One process, file-backed stores, atomic writes, an in-process lock. **Run exactly one replica per data volume.** There is no cross-process locking; see [operations.md](operations.md#7-storage-backup-and-restore).
