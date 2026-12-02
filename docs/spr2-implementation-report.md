# SPR 2 implementation report: production readiness

Built on SPR 1 in a separate copy (`a2ui-catalog-service-spr2`). Scope: optional API-key authentication with roles, audit log, ETag and
Cache-Control, observability, failure handling, operations documentation and a Dockerfile. No LLM calls, no executable code served, no new
dependency (stdlib and the existing FastAPI/Starlette/anyio only). Operating guide: [operations.md](operations.md); decisions 50-59 in [decision-log.md](decision-log.md).

## Files

New (application): `backend/app/security/{auth,policy}.py` (keys, roles, operation table), `backend/app/ops/{middleware,audit,metrics,ratelimit,readiness,context,logs,openapi}.py`,
`backend/app/api/routes/ops.py` (`/ready`, `/metrics`, `GET /api/v1/audit`).
Changed (application): `backend/app/main.py` (wiring, CORS, OpenAPI decoration, description), `backend/app/core/config.py` (new settings only), `backend/app/api/errors.py` (three optional fields on the `ErrorResponse` model).
New (delivery): `Dockerfile`, `.dockerignore`, `docker-compose.example.yml`, `docs/operations.md`, this report.
Changed (docs): `README.md`, `docs/consuming-the-api.md`, `docs/decision-log.md`.
New tests: `backend/tests/{spr2_support,test_spr2_auth,test_spr2_audit,test_spr2_http,test_spr2_ops,test_spr2_live,test_spr2_compat}.py` (105 tests).
No SPR 1 route, model, store or catalogue file was changed; the route functions are untouched (everything operational happens in the middleware and the new routes).

## Tests (observed)

Run from `backend/` with `.venv/bin/python -m pytest -q`:

| Run | Result |
|---|---|
| SPR 1 baseline (in the SPR 2 copy before changes, as given) | 547 passed, 1 skipped |
| Full suite after SPR 2 | **652 passed, 1 skipped** in 105 s (547 SPR 1 + 105 new) |
| New files only: auth 43, audit 17, http 25, ops 14, live 3, compat 3 | 105 passed |

The one skipped test is the SPR 1 ARKA drift check that needs `ARKA_CATALOG_PATH`; it is skipped as before.

Coverage of the brief's behaviour list: auth matrix (3 modes x 5 principals x 9 request kinds, 401/403 paths, key and key digest absent from logs, audit, errors, metrics and headers, `compare_digest`
against every entry, fail-closed startup in-process and in a real subprocess); audit (each of the ten write kinds with pending+final, denied 401/403/413/429, conflict, error, request ids, all filters, paging, corrupt and torn lines,
audit failure before and after the commit, concurrent appends from threads and concurrent HTTP writes); ETag/304 and Cache-Control per route class, the ETag == `X-Catalog-Sha256` == snapshot sha256 cross-check, deprecation changing
only the record's ETag, `Vary`; request-id propagation; access log shape; readiness (not loaded, corrupt component store, corrupt version store, tampered snapshot, broken builder, unwritable data dir, unwritable audit dir/file, recovery);
metrics parsed strictly and counters moved; body limit (declared and chunked); rate limit with an injected clock; error handler and the 5xx codes; CORS; OpenAPI security/role/304 documentation and the route-coverage test of the operation table; goldens and the arka 1.3.0 hash re-asserted.

## Changes to SPR 1 tests

One assertion was changed, in `backend/tests/test_component_registration.py::test_failed_write_on_register_changes_nothing`: the check that the data directory holds only the store file after a failed write
now ignores `audit.jsonl`, which SPR 2 writes beside the stores by default (the write-ahead `pending` record exists before the store write fails). Its purpose (no temp file is left behind) is unchanged.
No other SPR 1 test or golden was modified.

## Behaviour with authentication disabled (the default)

Bodies and `X-Catalog-*` headers are byte-identical to SPR 1 (goldens `tests/golden/*`, arka 1.3.0 document hash `39577a0acfbfe4dcd6573460df76a8d4b470ad80f6193d2943ede819e4da8bc8` re-asserted in `test_spr2_http.py` and `test_spr2_compat.py`).
Added: headers `X-Request-ID`, `ETag`, `Cache-Control` (no `Vary` when auth is off); routes `/ready`, `/metrics` (open in this mode), `GET /api/v1/audit` (open in this mode); the audit file in the data directory.

## Deviations from the brief (and why)

1. **`request_id` in error bodies only for errors SPR 2 produces** (401, 403, 413, 429, 5xx, `/ready` 503). SPR 1 error bodies are unchanged and carry the id in `X-Request-ID` only. A SPR 1 test asserts the exact `catalog_not_found` body (decision 52).
2. **The version record (`GET /versions/{v}`) is `no-cache`, not `immutable`**, and its ETag is `"<sha256>"`, or `"<sha256>-deprecated"` once deprecated. Its body changes once (deprecation), so a year-long cache would hide it. The snapshot-derived resources (`components`, `components/{name}`, `schema`, `instructions`) are `public, max-age=31536000, immutable` with ETag == snapshot sha256 (decision 55).
3. In `all` mode `public` is replaced by `private` in Cache-Control (a shared cache must not serve keyed responses). With `disabled` and `writes` the strings are exactly as specified.
4. Audit write-ahead design (decision 53) with `X-Audit-Incomplete: true` when the final record fails after the commit; the brief asked to choose and document.
5. One SPR 1 test assertion adjusted (above).
6. The cumulative patch is generated with an extra `--exclude .git`, because the original baseline directory contains a `.git` folder the copies do not (the SPR 1 patch did the same).

## Verification of the delivery files

* `docker compose -f docker-compose.example.yml config -q`: exit 0 (parses; the secret file it names is created by the operator).
* `docker build` of the `Dockerfile`: succeeded (Docker 29.9.1; it pulled `python:3.12-slim` and the pinned requirements). Running the image with `CATALOG_AUTH_MODE=writes`, `--read-only`, a named volume: `/ready` 200, unauthenticated write 401, keyed write 201,
  process uid 10001, audit and store files created in the volume, container health `healthy`. The test image, container and volume were removed afterwards. The compose file itself was not started.

## Limitations

* Single process and single instance: no cross-process locking; rate limit, metrics and the readiness cache are per process.
* Keys are static, read at startup (restart to rotate); no expiry, users, sessions or per-catalogue permissions.
* The audit log is append-only by convention, not tamper-evident; `GET /api/v1/audit` scans the file linearly; rotation is external.
* `X-Audit-Incomplete` is the only signal when the final record fails after a commit; a crash between the `pending` and final records leaves a `pending` record without outcome.
* Responses are buffered in memory (fine for the current document sizes; not for streaming responses, which the service has none of).
* The rate limit keys anonymous clients by peer IP, which is the proxy's address behind a proxy; forwarded headers are not trusted.
* Authentication failures on open read routes are not throttled; metrics counters reset on restart; `/metrics` and audit are open when authentication is disabled.
* No TLS in the service (terminate it in a proxy). Docker/compose were verified as described above only; no orchestrator (Kubernetes) manifests are provided.
* Upgrade/rollback and backup procedures in `operations.md` are documented, not rehearsed against a production data set.
