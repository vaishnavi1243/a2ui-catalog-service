# SPR 1 implementation report

Work area `/Users/vaishnavi/Developer/a2ui-catalog-service-spr1` (a copy of `a2ui-catalog-service`), delivered as a patch against the
baseline. Contract: [implementation-sequence-and-spr1-contract.md](implementation-sequence-and-spr1-contract.md). No git operation was run.

## What was built

* Immutable catalogue versions for every catalogue: SHA-256 over canonical JSON, publish (201), idempotent republish (200), immutable
  conflict (409 `catalog_version_immutable`), list in SemVer order with `latest`, version-specific document, components, component, schema,
  instructions and validate, deprecation, store `data/catalog_versions.<slug>.json` (format 1, atomic, corrupted file refuses startup).
* `X-Catalog-Sha256` header on the live `GET /catalogs/{slug}` (body unchanged).
* Custom component lifecycle: drafts (create, list, get, replace, delete), publish, deprecate, history, per-revision detail; immutable
  revisions kept after deletion; `POST /components` unchanged (create and publish at once).
* Component store format 2 (`components`, `drafts`, `history`); format 1 loads as published; an empty store keeps the format 1 shape.
* New routes only on the scoped router; the legacy `/catalog/...` router is untouched (legacy bodies do not gain the new `deprecation` field).

## Files changed (against the baseline)

Code (`backend/app`): `api/errors.py` (extra body fields), `api/routes/catalog.py` (shared helpers moved out, hash header, mounts the new
routers on the scoped form, one new 409 code on `POST /components`), `api/routes/deps.py` (new, helpers moved from `catalog.py`),
`api/routes/versions.py` (new), `api/routes/lifecycle.py` (new), `catalog/builder.py` (deprecation metadata and instructions marker),
`catalog/clock.py`, `catalog/hashing.py`, `catalog/semver.py`, `catalog/versions.py` (new), `catalog/definitions.py` (`replacing=`),
`catalog/models.py` (deprecation, draft, revision models), `catalog/registry.py` (`replace`), `catalog/service.py` (versions, drafts,
publish, deprecate, history), `catalog/store.py` (format 2, shared atomic writer), `main.py` (OpenAPI description).
Tests (`backend/tests`): new `test_spr1_hash.py`, `test_spr1_versions.py`, `test_spr1_lifecycle.py`,
`test_spr1_post_components_regression.py`, `support/ts_catalogue_check.mjs`, `golden/arka_catalog_1_3_0.json`,
`golden/default_catalog_served.json`; `conftest.py` (fixtures appended, nothing changed); `test_component_registration.py` (one line, below).
Docs: `README.md`, `docs/versioning.md`, `docs/consuming-the-api.md`, `docs/arka-catalog.md` (1.2.0 / 8 components corrected to 1.3.0 / 10),
`docs/decision-log.md` (decisions 46 to 49), this report, and the contract file `docs/implementation-sequence-and-spr1-contract.md`
(present in the work area, not in the baseline).

## Test changes

One existing test line was changed, with this reason:

* `tests/test_component_registration.py::test_registration_is_persisted_to_the_json_file`: `doc["format_version"] == 1` became `== 2`.
  The contract moves `custom_components.<slug>.json` to format 2 (which stores history) as soon as a component is published. The same
  test's assertion that the freshly created empty store is exactly `{"format_version": 1, "components": []}` is unchanged and still
  holds (an empty store keeps the format 1 shape). Every other existing test is byte-identical: 378 passed, 1 skipped, as before.

## Tests run (observed)

| Command (from `backend/`) | Result |
|---|---|
| `.venv/bin/python -m pytest -q` | **547 passed, 1 skipped**, 2 warnings, about 91 s (379 existing + 168 new; the skip is the pre-existing one) |
| `.venv/bin/python -m pytest -q tests/test_spr1_*.py` | 168 passed |

New tests by acceptance criterion: publish, idempotent republish, 409, SemVer ordering, version-specific retrieval and validation,
deprecation, restart persistence, corrupted store (11 malformed variants for versions, 12 for the component store), failed writes,
concurrency (48 threads on one version, 30 on different versions, HTTP, publish racing registration), draft/publish/deprecate/history,
immutability across deletion and draft edits, 403 for standard and developer components, `POST /components` regression pins, legacy
router has no new routes, no catalogue-specific literals in the versioning code, three catalogues (`default`, `arka`, and `acme` built in
the test with its own id), every new route and error code in OpenAPI.

Hash verification:

* The served `arka` document hashes to `39577a0acfbfe4dcd6573460df76a8d4b470ad80f6193d2943ede819e4da8bc8`, equal to the `sha256` in
  ARKA's `contracts/registry/a2ui-analytics-catalog.lock.json`; computed before any change, and asserted in a test.
* The `arka` and `default` bodies are byte-identical to the unmodified baseline's (run read-only from the baseline venv with a temporary
  `CATALOG_DATA_DIR`; also `/instructions`). Goldens are in `tests/golden/`.
* ARKA's own TypeScript (`catalogue.ts`, imported read-only with `node --experimental-transform-types`; plain type stripping cannot
  parse its constructor parameter properties) was run on a 16-document corpus: canonical form and hash equal to Python's for every one,
  including the live `arka` document; `verifyAgainstPin` accepts the new service's `arka` output and its published `1.3.0` snapshot and
  rejects a tampered document. These tests skip when Node or the ARKA checkout is absent.

## Deviations and divergences

* The hash rule equals `json.dumps(..., sort_keys=True, separators=(",", ":"), ensure_ascii=False)` for every document without floats and
  without integers beyond 2^53-1, which includes both live documents. Where Python and JavaScript disagree the service follows
  JavaScript (UTF-16 key order, ECMAScript number text) or rejects the value (integers beyond 2^53-1, NaN, Infinity, lone surrogates).
  Table in `docs/versioning.md`.
* Snapshot records also store the component definitions (needed for version-specific component routes); the document is stored verbatim.
* `latest` is the highest SemVer among versions that are not deprecated (the contract does not say; decision 48).
* The component and version stores both lose nothing on a failed write; the version store file is created by the first publish, not at
  startup (the component store keeps its create-at-startup behaviour, which existing tests assert).

## Blockers

None.

## Open decisions

1. Should `latest` ignore deprecated versions (as implemented) or not?
2. `GET /components/{name}/history` for a standard or developer component returns an empty list (200); 404 is the alternative.
3. A format 1 component store loads with `published_at` set to the file's modification time until the next write persists it.
4. Component revisions are never erased, so a deleted name can come back only with identical content at the same version or a higher version.
5. Out of scope and untouched: auth, ETag, audit, metrics, request ids (SPR 2); the stores remain single-instance.

## Patch verification

`/Users/vaishnavi/Developer/spr1.patch` (`diff -ruN`, excluding `.venv`, `__pycache__`, `.pytest_cache`, `data`, `.git`) was applied with
`patch -p1` (dry run, then real) to a fresh rsync of the baseline: it applied cleanly, the result was identical to the work area, and the
full suite there, using the baseline venv, gave 547 passed, 1 skipped. The work area's `data/` is identical to the baseline's
(`custom_components.json` and `custom_components.arka.json`); tests write only to temporary directories.
