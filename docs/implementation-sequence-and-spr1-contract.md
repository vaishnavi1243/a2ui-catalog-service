# Implementation sequence, branch/base relationships and SPR 1 contract

Approved 2026-12-02. Nothing is pushed, committed, merged or opened as a PR. Decision log: `docs/platform-plan-and-decisions.md` (in the baseline) and the "Decisions" section below.

## 1. Sequence and bases

| Order | Unit | Repository | Local base | Work area |
| --- | --- | --- | --- | --- |
| 0 | Baseline commit | a2ui-catalog-service | none (user commits the existing tree) | `/Users/vaishnavi/Developer/a2ui-catalog-service` (left untouched) |
| 1 | SPR 1 immutable versions, hashes, lifecycle, version-specific retrieval and validation | a2ui-catalog-service | baseline | copy at `/Users/vaishnavi/Developer/a2ui-catalog-service-spr1`; delivered as a patch against the baseline (`diff -ruN`), because the baseline has no commit yet |
| 2 | SPR 2 production readiness (auth, ETag, observability, audit, ops docs) | a2ui-catalog-service | SPR 1 | later copy `...-spr2` |
| 3 | ARKA 1 complete A2UI v1.0 catalogue-service integration | arka | `feat/ARKA-326-all-changes-combined` (27a974e2) | new worktree `/Users/vaishnavi/development/arka-worktrees/arka-1-a2ui-catalogue-integration`, branch `feat/ARKA-267-a2ui-catalogue-integration` |

Why the combined branch is the ARKA 1 base: verified with `git merge-base --is-ancestor`, #108 (web) does NOT contain #105 (Runtime). #105 sits on #103 (Analytics); #108 sits on #101 (renderer). ARKA 1 needs both Runtime and web, and only the combined branch holds both. The PR is therefore reviewed against the combined branch; it retargets to `feat/integrations` only after #105 and #108 merge (user action). No existing PR or branch is touched.

Service version ARKA 1 requires: SPR 1 (version-specific retrieval and hash). SPR 2 is optional for ARKA 1 (it sends an optional API key only if configured).

## 2. SPR 1 contract (binding for ARKA 1)

### Hash rule (must equal ARKA's `hashCatalogue`)
`sha256` (lowercase hex) of the catalogue document serialised as compact JSON with object keys sorted at every level, UTF-8, non-ASCII not escaped (`json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`). The hash is of the whole served document including `x-catalogService`. **The hash is never stored inside the document.** The live `arka` document at version 1.3.0 must stay byte-identical to today (hash `39577a0a…8bc8` in ARKA's lock), proven by a test.

### Catalogue versions (all catalogues, by slug)
- `POST /api/v1/catalogs/{slug}/versions` body `{"version": "x.y.z" (optional; default = the live catalogue's catalogVersion), "notes": str (optional)}`. Freezes the current live document and its instructions. 201 with the version record. Same version and same hash already published: 200, same record (idempotent). Same version, different hash: **409 `catalog_version_immutable`** (the body states both hashes). Invalid SemVer: 422.
- `GET /api/v1/catalogs/{slug}/versions` -> `{"catalog": {slug, catalog_id}, "latest": "x.y.z"|null, "versions": [{version, status, sha256, published_at, protocol_version, component_count, notes}]}` ordered by SemVer ascending; `status` is `published` or `deprecated`.
- `GET /api/v1/catalogs/{slug}/versions/{version}` -> `{version, status, sha256, published_at, protocol_version, catalog_id, notes, document}`; headers `X-Catalog-Id`, `X-Catalog-Version`, `X-Catalog-Sha256`. 404 `catalog_version_not_found`.
- `GET .../versions/{version}/components`, `/components/{name}`, `/schema`, `/instructions`: same shapes as the live routes, served from the frozen snapshot.
- `POST .../versions/{version}/validate`: same body and result as live `/validate`, validated against the frozen snapshot.
- `POST .../versions/{version}/deprecate` body `{"reason": str}` -> status `deprecated` (hash unchanged; still retrievable and valid). 404/409 as appropriate.
- Live `GET /api/v1/catalogs/{slug}` gains the response header `X-Catalog-Sha256` (hash of the live document); the body is unchanged.
- Store: `data/catalog_versions.<slug>.json` (format_version 1), atomic write (temp file, fsync, replace), corrupted file refuses to start (same rules as `CustomComponentStore`). Published versions are append-only; there is no update or delete of a snapshot.

### Custom component lifecycle (API-managed components)
States `draft` -> `published` -> `deprecated`.
- `POST /components` keeps today's behaviour (creates and publishes at once) so existing clients and the 379 tests keep working.
- Drafts: `POST /drafts` (same body as `ComponentCreate`; the name may equal a published component only if `version` is higher than the published one), `GET /drafts`, `GET /drafts/{name}`, `PUT /drafts/{name}` (replace), `DELETE /drafts/{name}`, `POST /drafts/{name}/publish`. Drafts are stored but are NOT in the live catalogue, `/components`, `/schema`, `/instructions` or `/validate`.
- Publishing validates exactly as `POST /components` does (including examples) and appends an immutable revision to the component's history. Re-publishing an existing name+version with different content: **409 `component_version_immutable`**.
- `POST /components/{name}/deprecate` body `{"reason": str, "replaced_by": str|null}`: the component stays in the catalogue and validates, is marked deprecated in its metadata and in instructions. Standard and developer components cannot be deprecated through the API (403 `component_read_only`).
- `GET /components/{name}/history` -> revisions `[{version, status, sha256, published_at, deprecated_at, deprecation}]`; `GET /components/{name}/versions/{version}` -> that revision's detail. Component `sha256` is over the canonical JSON of its definition.
- Store: the existing `custom_components.<slug>.json` moves to `format_version` 2 (`components`, `drafts`, `history`); format 1 files load unchanged as published. Writes stay all-or-nothing.
- Deprecation adds fields to the live document only for a deprecated API component; no existing built-in component changes, so the `arka` document hash is unchanged.

### Out of scope for SPR 1
Auth/RBAC, ETag/Cache-Control, rate limit, audit log, metrics, request IDs, `/ready` (SPR 2). Pagination and search only where justified (not needed by SPR 1).

## 3. SPR 1 acceptance criteria
1. All 379 existing tests still pass unchanged (a change to an existing test needs a written reason in the decision log).
2. The live `arka` document's sha256 equals `39577a0acfbfe4dcd6573460df76a8d4b470ad80f6193d2943ede819e4da8bc8` (to be re-verified against ARKA's lock) and the Python hash of the live document equals the TS `hashCatalogue` for the same file (cross-checked with a Node run).
3. Publishing, idempotent re-publish, immutable conflict, version-specific retrieval and validation, deprecation, restart persistence, corrupted-store refusal, concurrent publish safety: each has a test.
4. Draft/publish/deprecate/history, immutability, 403 for built-ins, restart persistence: each has a test.
5. OpenAPI documents every new route and error code; `docs/` updated (stale 1.2.0 / 8-component text corrected, versioning doc, consuming-the-api doc).
6. No LLM call, no executable code accepted or served.

## 4. ARKA 1 deliverables and acceptance criteria (summary)
Deliverables: A2UI v1.0 deterministic foundation released from the held tree (`@arka/a2ui-catalog` client with pin, hash check, update tool; renderer registry with start-up coverage check; Runtime `a2ui_compile` and `a2ui_validation` against the pinned snapshot; web `useA2uiAnswer` and `A2uiAnswerSurface`; pinned snapshot and lock as build artefacts, not a source of truth); the version-specific retrieval from SPR 1; agent instructions from the service; behind `A2UI_ENABLED` (default off, unchanged legacy renderer); no `.env*` file; no LLM composer.
Acceptance: flag off = Ask ARKA identical to today; flag on = components discovered from the real service and rendered by registered renderers; wrong version/hash, unknown component, unavailable service each fail closed with a named reason; integration tests start the real service (not only mocks) and run in CI form; existing PR branches unmodified.

## 5. Decisions
| ID | Decision | Why |
| --- | --- | --- |
| S01 | Work on a copy of the service and deliver a patch | Baseline has no commit and the user will commit it after review; editing in place would mix my changes into their baseline. |
| S02 | Hash covers the whole served document, never stored inside it | Must equal ARKA's existing `hashCatalogue` and keep the pinned 1.3.0 hash valid. |
| S03 | `POST /components` keeps create-and-publish; drafts are a new `/drafts` group | Backward compatibility with 379 tests and existing clients. |
| S04 | Snapshot publish may override `catalogVersion`, `catalogId` stays | The `arka` catalogId is fixed by ARKA's contract; ARKA pins (id, version, sha256) together. |
| S05 | ARKA 1 based on the combined branch | #108 does not contain #105 (verified). |
| S06 | ARKA 2 not created | Approved by the user. |
