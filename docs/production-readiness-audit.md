# Production readiness audit: A2UI Catalog Service

Date: 2026-12-14. Branch `feat/line-chart-drill` at `550d9ab` plus the uncommitted changes listed in section D. Nothing was committed, pushed, merged or deployed.
ARKA repositories were only read (the main checkout and four worktrees, read-only); none was modified.

## A. Overall status: READY WITH DOCUMENTED LIMITATIONS

The service software and its container are in good shape: the full test suite passes, the static scans are clean, the container builds, runs hardened, survives restart,
stops gracefully and refuses to start on corruption or bad configuration. "Ready" holds only if the **preconditions in sections E and F are met**; two of them are real
blockers if skipped (restoring the published-version state, and turning authentication on). This audit did **not** validate any target environment: there is no
ingress/TLS, Kubernetes, CI runner, secrets manager or monitoring stack here, so those are listed as not validated rather than assumed.

## B. Audit results by area

| Area | Inspected and validated | Issues found | Fixed | Remaining risk |
|---|---|---|---|---|
| Independence (3) | Imports, config, Dockerfile, tests, git history; `grep` of `app/` for consumer references | The `arka` catalogue is hard-wired into `CatalogHub.default_set`; tests read an ARKA checkout when `ARKA_ROOT` is set | `CATALOG_ENABLED_CATALOGS` (decision 61); `default` alone serves with no ARKA catalogue or store file (tested); neutrality of `default` asserted by a test | ARKA contract is still bundled data in the image (R1) |
| Catalogue integrity (4) | Existing suites (registry, builder, validation, surface, lifecycle, versions, hash, goldens) re-run; scenarios below | None new | - | Dependency declarations between components do not exist in the model (no `dependencies` field); out of scope of the current design |
| API contract (5) | Probed 30+ request shapes against a live server; OpenAPI served (31 paths, 39 operations); an existing test asserts every operation is documented with its errors and examples | `limit` is not a parameter, so `?limit=0` is silently ignored (there is no pagination; 29 to ~320 components return in one 90 KB response, 6 ms) | - | No pagination; add it if catalogues grow past a few thousand components (M2) |
| Security (6) | bandit, pip-audit, ruff security rules, live auth probes in the container, key-in-logs check | Default auth mode is `disabled`; no warning | Startup WARNING when disabled (decision 64); default unchanged for compatibility | Open by default (R2); reads and `validate` are open in `writes` mode by design; no read rate limit; no TLS in the service |
| Error handling (7) | 9 bad-configuration cases, store corruption in the container, unwritable data dir, malformed and hostile bodies | `CATALOG_MAX_BODY_BYTES=0` started and rejected every body; `CATALOG_CATALOG_VERSION=banana` started; negative rate limit accepted | Settings validators (decision 60) | Echoed unknown names in 404 details are not truncated (up to the URL limit); low |
| Performance (8) | 300 concurrent reads, 3,001-component validation, 300 registrations, memory | Validation costs ~2 ms per component (SDK deep-copies the schema per component); the 1 MiB body cap alone allows ~15,000 components (~30 s CPU) on an open route | `CATALOG_MAX_VALIDATE_COMPONENTS` (decision 62) | Each validation still occupies a worker thread; no per-IP read rate limit |
| Deployment (9) | `docker build`, image inspect, hardened `docker run`, stop timing, restart, restore | Image contained pytest, httpx and 6 more test-only packages; no version metadata; no CI | Runtime/dev requirements split (63); OCI labels (66); CI workflow written (66) | CI workflow never run on a runner; base image and pip installs are not hash-pinned |
| Consumer readiness (10) | ARKA's catalogue client (read-only), ARKA's lock files and snapshots, ARKA hash tests with Node | Published versions exist only in the git-ignored `data/` directory | Documented bootstrap and verified restore (operations.md section 8) | ARKA needs `CATALOG_AUTH_MODE` not `all` (see G) |
| Documentation (12) | Existing README, operations, versioning, consuming, adding-components, decision log | No architecture document; config table lacked new settings; stale test count | `architecture.md`, operations updates, decisions 60-66, README | - |

### Catalogue integrity scenarios (existing tests, re-run, all passing) and live probes

| Scenario | Outcome |
|---|---|
| Invalid / unsupported catalogue version (`9.9.9`, `abc`) | `404 catalog_version_not_found` listing published versions |
| Publish with a non-SemVer version | `422 invalid_catalog_version` |
| Re-publish same version, same content | `200` idempotent; different content `409 catalog_version_immutable` with both hashes |
| Duplicate component identifier | `409 component_exists` (also within one payload: `duplicate_id`) |
| Missing component / missing reference | `404 component_not_found` with available names; `dangling_reference`, `missing_root` in payload validation |
| Malformed metadata or schema on registration | `422 invalid_component_definition` with a list of problems; forbidden keywords, unsafe regexes, size and depth limits |
| Missing required / unknown properties | validation result codes (`missing_required_property`, `unsupported_property`) |
| Empty catalogue / empty payload | empty `versions` list is `200`; empty payload is a `200` result with `invalid_payload` |
| Deprecated components and versions | still served and validated; flagged; never deleted |
| Rollback | stop, redeploy previous image, start; stores are forward and backward readable (operations.md section 9); tested only as a restart on the same volume |
| Upgrade / migration | no migration exists or is needed (store `format_version` 1); not exercised across a real format change |

### Live edge cases run in this audit

| Edge case | Result |
|---|---|
| Unknown catalogue, component, version, path; wrong method | 404 / 404 / 404 / 404 / 405, all `{detail, code}` |
| Invalid JSON, empty body, wrong content type, non-object body | 422 or 400 with the error shape, no stack trace |
| JSON nested 100,000 deep | `400 bad_request`, no crash, no 500 |
| Body over 1 MiB | `413 payload_too_large` |
| `validate` with both / neither / null / list / string inputs | 422 with a clear message |
| NUL byte, 5,000-character and Unicode names, path traversal attempt | 404, no file access, no crash |
| 300 concurrent reads of the 82 KB ARKA document (32 threads) | 0 errors, ~170-205 requests/s, p95 240 ms |
| 300 sequential component registrations | 93 ms to 154 ms each, store 854 KB, process RSS ~80 MB |
| 3,001-component surface validation | 5.9 s, valid (now refused above the 5,000 default; 5,001 is `422`) |
| Container `docker stop` | exits 0 in 1 s (graceful) |
| Container restart | registered component persisted; audit log shows every attempt including 401 and 422 |
| Corrupted component store | container exits with code 3 and a message naming the file; the file is not rewritten; restoring the file (owned by uid 10001) recovers |
| Unwritable data directory (host) | startup fails with `StoreWriteError` naming the file |
| Invalid environment (`AUTH_MODE=sometimes`, `MAX_BODY_BYTES=abc` or `0`, `ENABLED_CATALOGS=arka`, `AUTH_MODE=writes` without keys, invalid keys JSON) | process exits non-zero before serving |
| Wrong API key | `401` with `WWW-Authenticate: Bearer ... error="invalid_token"`; the key appears nowhere in the container logs |
| `/metrics`, `/api/v1/audit` without a key in `writes` mode | `401`; with the admin key `200` |

## C. Test results (actual runs)

| Check | Result |
|---|---|
| Baseline, before any change | 835 passed, 4 skipped |
| Final at the time of the audit (`pytest -q`, 138 s) | **875 passed, 5 skipped**, 0 failed, 2 deprecation warnings (Starlette suggests `httpx2`; httpx `content=` notice). After the dead-code cleanup and the deployment-readiness work the suite is 897 passed, 5 skipped |
| The 5 skips | All need an ARKA checkout (`ARKA_ROOT`, `ARKA_CATALOG_PATH`). Run with `ARKA_ROOT=~/development/arka` and `ARKA_CATALOG_PATH=<that checkout's a2ui-analytics-catalog.v1.json>`: `test_arka_catalog.py` + `test_spr1_hash.py` = **375 passed, 0 skipped** (includes the Node check that ARKA's TypeScript `hashCatalogue` equals the service's hash) |
| New tests | 40 in `tests/test_production_readiness.py` (settings, catalogue selection, validate bounds, hostile bodies, auth posture, Docker and requirements files), plus 1 new env-gated ARKA test and a corrected drift test. Mutation-checked: removing the size check or the SemVer check makes 3 tests fail each |
| bandit (`-r app`) | No issues (0 low, 0 medium, 0 high) |
| pip-audit, runtime pins (24) and dev pins | No known vulnerabilities (uses the public advisory database; online check at audit time) |
| ruff (E, F, W, B, S) | Clean after removing 6 unused imports and one useless expression; B008 (FastAPI `Depends`/`Body` defaults) is the framework idiom and was excluded |
| `docker build` | Succeeded, twice (image `a2ui-catalog-service:audit`); user 10001, 27 installed packages, no test tooling |
| Hardened `docker run` (`--read-only`, `--cap-drop ALL`, `no-new-privileges`, secret mounted read-only) | Healthy, `/ready` 200 |
| Dockerfile lint (hadolint), image CVE scan (trivy/grype), compose stack run | **Not run** (tools not installed). Since the audit: the compose file is validated with `docker compose config` locally and in CI, but the stack has not been started |
| Load / soak | One short run (above); no soak test, no sustained-load test |

## D. Changes made

* **Modified:** `Dockerfile`, `README.md`, `backend/app/core/config.py`, `backend/app/catalog/hub.py`, `backend/app/api/routes/{catalog,deps,versions,lifecycle}.py`, `backend/app/catalog/service.py`, `backend/app/ops/context.py`, `backend/requirements.txt`, `backend/tests/test_arka_catalog.py`, `docs/decision-log.md`, `docs/operations.md`.
* **New:** `backend/requirements-dev.txt`, `backend/tests/test_production_readiness.py`, `.github/workflows/ci.yml` (not run), `docs/architecture.md`, this report.
* **Behaviour changes:** invalid settings now stop startup; `validate` refuses more than 5,000 components (422); `CATALOG_ENABLED_CATALOGS` and `CATALOG_MAX_VALIDATE_COMPONENTS` added (defaults preserve existing behaviour); a WARNING when auth is disabled; the image no longer contains test packages. No endpoint, response shape or stored format changed.
* **Not changed on purpose:** the default auth mode, the file-backed stores, the single-instance model, the bundled ARKA contract.

## E. Remaining blockers and priorities

**Critical (must be handled before consumers depend on the deployment)**
1. **Published-version state is outside the repository and image.** The six ARKA versions (1.3.0, 1.4.0, 1.5.0, 1.7.0, 1.8.0, 1.9.0) live only in `data/catalog_versions.arka.json` (git-ignored, docker-ignored). A fresh volume serves none: ARKA branches pinned to 1.3.0 or 1.5.0 would get 404. Restore the stores into the new volume with the verified tool `python -m app.ops.restore` (procedure in operations.md section 8); back the volume up. 1.6.0 was never published; ARKA's checked-out pins are 1.3.0, 1.5.0 and 1.9.0.
2. **Authentication is off unless configured.** Run `CATALOG_AUTH_MODE=writes` (or `all` once consumers send keys) with a keys file; without it anyone who can reach the service can publish, register, delete, read the audit log and scrape metrics.

**High**
3. TLS is not terminated by the service: deploy behind a TLS proxy; keys are bearer credentials. Not validated here.
4. One replica only (no cross-process locking); no HA. A second replica can lose writes.
5. The CI workflow has since run green on a GitHub Actions runner (tests, pip-audit, bandit, image build, non-root check, readiness). The compose example is validated (`docker compose config`) but its stack has not been started; nothing here has run on a clustered platform.
6. Image reproducibility: base `python:3.12-slim` is a floating tag, pip installs are exact versions but not hash-verified. Pin the base by digest and use `pip --require-hashes` for release builds.
7. No image vulnerability scan (OS layer) was run.

**Medium**
8. The compose example now sets CPU, memory and pid limits (1 CPU, 256 MB, 128 pids); orchestrators other than compose still need their own (measured: ~80 MB RSS idle and after 300 registrations; validation is CPU-bound per request; give at least 1 CPU and 256 MB as a starting point, to be confirmed by your own load test).
9. No read-side rate limiting and no brute-force throttle for failed authentication; apply at the proxy.
10. No pagination on component lists; fine at current sizes (91 KB for ~320 components).
11. Keys are read at startup; rotation needs a restart (a few hundred ms of downtime on a single instance).
12. Unknown names are echoed untruncated in 404 details.
13. The deprecation warning about `httpx2` in the test client will become an error on a future Starlette.

**Optional**
14. R1: load consumer catalogues from the data volume instead of bundling them; R3: a read-only second instance for availability; R4: move to a database if the catalogue grows beyond hundreds of components.

## F. Deployment checklist

- [ ] Choose the version, build: `docker build --build-arg VERSION=<x.y.z> --build-arg REVISION=$(git rev-parse --short HEAD) -t a2ui-catalog-service:<x.y.z> .`; tag and record the image digest.
- [ ] Restore the data volume (stores owned by uid 10001, mode 600) and verify each pinned version's sha256 against the consumers' lock files.
- [ ] Create the keys file (digests, not plaintext), mount it read-only, set `CATALOG_AUTH_MODE=writes` (ARKA-compatible) and `CATALOG_AUTH_KEYS_FILE`.
- [ ] Put a TLS-terminating proxy in front; do not expose `/metrics` or `/api/v1/audit` publicly; apply request and read rate limits there.
- [ ] Run exactly one replica; set CPU/memory limits; configure the restart policy (note: a corrupted store exits with code 3 and will restart-loop under `restart: unless-stopped`; alert on it).
- [ ] Wire `/ready` to the orchestrator's readiness and `/health` to liveness; scrape `/metrics` with an admin key; ship the `a2ui.access` and `a2ui.error` logs.
- [ ] Schedule backups of the whole data volume (including `audit.jsonl`); rehearse a restore.
- [ ] Set `CATALOG_CATALOG_ID` to a URI you own for the default catalogue.
- [ ] Run the CI workflow once on your runner and confirm it is green.
- [ ] Rollback plan: keep the previous image tag and a pre-deploy volume snapshot (operations.md section 9).

## G. Consumer compatibility (ARKA)

Checked read-only against `~/development/arka` (branch `feat/ARKA-350-p9c-story-states-a11y-e2e`) and its worktrees:

| ARKA pin | Service result with the real data directory restored into a fresh container |
|---|---|
| 1.9.0 (main checkout lock `e2ee8e1d...`) | `/versions/1.9.0` sha256 equals the lock; the document equals ARKA's snapshot byte for byte; the live `arka` catalogue equals the snapshot too |
| 1.5.0 (worktree `combined`, `b7328bba...`) | sha256 equals the lock; document equals the snapshot |
| 1.3.0 (worktree `arka-1-a2ui-catalogue-integration`, `39577a0a...`) | sha256 equals the lock; document equals the snapshot |

* The contract the service exposes is **compatible with ARKA's existing integration and with its pinned versions**, provided the version stores are restored (section E, item 1). ARKA's client uses `GET /versions/{version}` and checks `X-Catalog-Id`, `X-Catalog-Version`, `X-Catalog-Sha256` and the canonical hash; all are served unchanged. ARKA's TypeScript hash implementation agrees with the service's (375 tests, including the Node check, pass with `ARKA_ROOT` set).
* **No consumer-side change is required** for `CATALOG_AUTH_MODE=disabled` or `writes`.
* **Incompatibility to avoid:** ARKA's client sends no credentials (`Accept` header only), so `CATALOG_AUTH_MODE=all` would answer its reads and its `update-catalogue` script with 401. Either keep `writes`, or change ARKA's client to send `Authorization: Bearer <reader key>` (a consumer-side change that was not made).
* ARKA uses a 5 s timeout, no retry, a 5-minute cache, and keeps its pinned snapshot when the service is unavailable. The service answers the 82 KB document in ~150 ms under 32-way concurrency, well inside the timeout; with `Cache-Control: public, max-age=31536000, immutable` on version resources, caching by ARKA or a proxy is safe.
* Not validated: ARKA's Python runtime (`a2ui_validation.py`, `a2ui_compile.py`) and the web renderer were not run; the ARKA checkout was not built.
* The older ARKA catalogue versions require the same restore. The service had no older ARKA contract file besides the published documents, so a lost `catalog_versions.arka.json` cannot be regenerated from the repository (the repo holds goldens for 1.3.0 to 1.9.0 under `backend/tests/golden/` that could be used to republish them, but their hashes would need to be re-verified first).

## H. What this audit could not validate

Any target environment (cluster, ingress, TLS, DNS), secrets-manager injection, a CI run, image OS-layer CVEs, the compose file at runtime, sustained load, multi-process behaviour (documented as unsupported), real disk-full and power-loss durability, NFS or other network file systems, Windows, and ARKA's runtime and web code paths.
