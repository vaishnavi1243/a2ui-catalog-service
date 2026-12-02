# A2UI Catalogue Platform — plan and decision log (Phase 0)

Date: 2026-12-02. Status: plan only; no service or ARKA code changed yet. Backup of the service before any edit:
`/private/tmp/claude-502/-Users-vaishnavi-development-arka/178b853c-9f10-4959-be5c-5da69a01bac3/scratchpad/catalog_service_backup` (85 files). This repo has no commits, so the backup is the only rollback.

## 1. Inspection findings

| Area | Found |
| --- | --- |
| Service tests | 379 passed, 1 skipped (`backend/.venv/bin/python -m pytest -q`) |
| Routes | `GET /health`; `/api/v1/catalogs[/{slug}]/components`, `/schema`, `/instructions`, `/validate`; `POST`/`DELETE` custom components; legacy `/api/v1/catalog/...` |
| Catalogues | `default` (standard A2UI v1.0 basic + custom) and `arka` |
| `arka` catalogue vs ARKA pin | Identical `$id`/`catalogId` `urn:arka:catalog:analytics:1.3.0`, protocol 1.0, same 10 components. The service docs that say 1.2.0 / 8 components are stale and must be corrected. |
| Missing (keyword scan of `app/`) | immutability, deprecation, content hash, ETag/Cache-Control, auth/RBAC, rate limit, audit log, request IDs, readiness, metrics, pagination/search, namespace handling |
| Partial | draft/publish wording appears in 3 files but there is no lifecycle state machine; versioning exists only as the catalogue version string |
| ARKA side (held, original tree only) | `@arka/a2ui-catalog` (adapters, `rendererNames.ts` coverage check, `update-catalogue.ts`), pinned contract + `.lock.json`, Runtime `a2ui_compile.py` / `a2ui_validation.py`, web `useA2uiAnswer` / `A2uiAnswerSurface`. `a2ui_compose.py` (LLM composer) stays out of scope. |
| Initial component list in the task | `ForecastChart` and `DrilldownTable` do not exist in ARKA's contract; not invented. Drill-down is `BarChart.drill*`; the table is `DataTable`. |

## 2. Decisions

| ID | Decision | Why |
| --- | --- | --- |
| P01 | Extend the existing service in place; add layers, do not rewrite. | 379 passing tests protect current behaviour. |
| P02 | Catalogue versions are immutable once published; a published version carries a SHA-256 of its canonical JSON. Changes publish a new SemVer. | Needed for lock files and drift detection. |
| P03 | Custom component lifecycle: `draft → published → deprecated`. Only drafts are editable; published are immutable; history is append-only. | Task requirement; keeps pinned consumers stable. |
| P04 | File-backed JSON store stays (no database, no migration). Writes are atomic (temp file + rename) behind a lock. | No DB migration unless justified; none is. |
| P05 | Auth is a static API-key to role map from settings (`reader`, `author`, `publisher`, `admin`); reads open only when configured so. Every write is audited to an append-only JSONL log. | Smallest mechanism meeting RBAC and audit; replaceable later. |
| P06 | ETag = catalogue content hash; `Cache-Control` and `If-None-Match` (304) on read endpoints. | Offline and cache requirement. |
| P07 | The API serves declarative definitions only; it never serves executable code. ARKA keeps its trusted renderer registry and fails start-up when a published component has no renderer. | Security rule. |
| P08 | ARKA's pinned contract is never overwritten implicitly. `update-catalogue --accept` is the only writer and rewrites snapshot, Runtime copy and lock together. | Pinned-contract rule. |
| P09 | ARKA integration lives on a NEW worktree/branch off `feat/ARKA-326-all-changes-combined`, with a new flag separate from `A2UI_ENABLED`; existing PR branches stay untouched; nothing committed, pushed or merged. | Task rules and the 11-PR sequence. |
| P10 | Second sample consumer is a small standalone app inside the service repo (`samples/`), using the same client contract. | Demonstrates reuse without touching ARKA. |
| P11 | Jira references used only for traceability: ARKA-267 and ARKA-324 (real keys from the user's list). | No invented IDs. |

## 3. Phases

0. Inspection, plan, decision log (this file).
1. Service hardening: models for version/hash/lifecycle, store atomicity, pagination/search, structured validation errors, request IDs, `/ready`, metrics, ETag/Cache-Control, fix stale docs.
2. Auth/RBAC, audit log, rate limit; lifecycle endpoints (publish, deprecate, history).
3. Lock file, hash verification and controlled update tooling (CLI) in the service plus ARKA's `update-catalogue.ts`.
4. ARKA integration (new worktree): pinned snapshot, renderer registry coverage check, Runtime validation against the pinned snapshot, new flag, legacy renderer kept.
5. 20 integration scenarios and CI consistency/lock checks.
6. Second sample app, docs, final report with the 15 deliverables.

## 4. Risks and open points

- The service repo has no commits; recommend the owner makes an initial commit before Phase 1 (not done by me).
- Auth model (P05) and the file-backed store (P04) are decisions the platform owner may want to change.
- ARKA-side work depends on the held A2UI files in the original tree; they are not in any PR, so the new branch copies them read-only.
