# Operating the A2UI Catalog Service (SPR 2)

Everything here is implemented in `backend/app/{security,ops}/` and covered by `backend/tests/test_spr2_*.py`.
The service stays a single-process, file-backed API. SPR 2 adds authentication, an audit log, caching headers, observability and
failure handling around it; it changes no catalogue behaviour.

## 1. Configuration reference

Every setting is an environment variable with the prefix `CATALOG_` (`backend/app/core/config.py`).

| Variable | Default | Meaning |
|---|---|---|
| `CATALOG_API_PREFIX` | `/api/v1` | URL prefix of the API |
| `CATALOG_CATALOG_ID` | `https://a2ui-catalog-service.local/catalogs/default/v1_0/catalog.json` | `catalogId` of the `default` catalogue. Set it to a URI you own |
| `CATALOG_CATALOG_TITLE` / `CATALOG_CATALOG_DESCRIPTION` | built-in text | Title and description of the `default` catalogue |
| `CATALOG_CATALOG_VERSION` | `0.1.0` | Version of the live `default` catalogue |
| `CATALOG_PROTOCOL_VERSION` | `1.0` | A2UI protocol version |
| `CATALOG_DATA_DIR` | `<project>/data` | Directory of the component stores, version stores and (by default) the audit log |
| `CATALOG_AUTH_MODE` | `disabled` | `disabled`: open, exactly as SPR 1. `writes`: reads and `validate` open, every write needs a key. `all`: everything except `/health` and `/ready` needs a key |
| `CATALOG_AUTH_KEYS` | unset | JSON object of keys (see 2). Inline; prefer the file in production |
| `CATALOG_AUTH_KEYS_FILE` | unset | Path of a file holding the same JSON object. May be combined with `CATALOG_AUTH_KEYS` (duplicates are an error) |
| `CATALOG_AUDIT_FILE` | `<data_dir>/audit.jsonl` | Audit log file (JSON Lines) |
| `CATALOG_LIVE_MAX_AGE_SECONDS` | `0` | `Cache-Control` of live resources: `0` gives `no-cache` (always revalidate with the ETag); `N` gives `max-age=N` |
| `CATALOG_MAX_BODY_BYTES` | `1048576` | Largest request body; more is `413 payload_too_large` |
| `CATALOG_WRITE_RATE_LIMIT` | `0` (off) | Write requests allowed per principal (key name; client IP when anonymous) per window; excess is `429 rate_limited` with `Retry-After` |
| `CATALOG_WRITE_RATE_WINDOW_SECONDS` | `60` | The window of the rate limit |
| `CATALOG_CORS_ORIGINS` | empty (no CORS headers) | Comma-separated allowed origins, or `*`. Credentials are never allowed |
| `CATALOG_ACCESS_LOG` | `true` | One JSON line per request on the `a2ui.access` logger |
| `CATALOG_MAX_VALIDATE_COMPONENTS` | `5000` | Most components one `validate` request may carry; more is `422 payload_too_large`. Validation costs about 2 ms per component (measured), so this bounds the CPU one request can hold |
| `CATALOG_ENABLED_CATALOGS` | `default,arka` | Comma-separated catalogues this process serves. `default` is required. `default` alone runs the service without any consumer's catalogue (no `arka` routes, no ARKA store file) |

An invalid value stops startup with a clear error and a non-zero exit code (container exit 1). Beyond types, these are checked: `CATALOG_CATALOG_VERSION` must be SemVer,
`CATALOG_MAX_BODY_BYTES`, `CATALOG_MAX_VALIDATE_COMPONENTS` and `CATALOG_WRITE_RATE_WINDOW_SECONDS` at least 1, `CATALOG_WRITE_RATE_LIMIT` and `CATALOG_LIVE_MAX_AGE_SECONDS`
0 or more, `CATALOG_ENABLED_CATALOGS` must include `default` and name only known catalogues. With `CATALOG_AUTH_MODE=disabled` the service logs a WARNING at startup
(logger `a2ui.startup`) because every route, including writes, `/metrics` and the audit log, is then open.

## 2. Authentication and roles

`CATALOG_AUTH_MODE` is `disabled` by default so existing deployments behave exactly as before. Turn it on with a key set:

```json
{
  "ci-publisher-key-0123456789abcdef": {"name": "ci-publisher", "role": "publisher"},
  "sha256:5f9ae5fdc24ece3feb5d46ed943e3ddd7a994b3ed4532135c49b4a4a47baf169": {"name": "ops", "role": "admin"}
}
```

* An entry's key is either the **plaintext key** (at least 16 characters) or its **SHA-256 digest**, written `sha256:<64 hex>` or as
  exactly 64 hex characters. Only digests are kept in memory; a presented key is hashed and compared to every digest with
  `hmac.compare_digest` (no early exit). A key is never logged, audited or returned. Prefer digests in files so a leaked file
  does not leak keys: `printf %s "$KEY" | shasum -a 256` (or `sha256sum`). (A 64-character hex plaintext key would be read as a digest; use another form.)
* `name` (1-64 characters of letters, digits, space and `._@:-`) identifies the actor in the audit log and the access log.
* Send the key as `Authorization: Bearer <key>` or `X-API-Key: <key>`. `Authorization` wins when both are present.

| Role | May do (cumulative) |
|---|---|
| `reader` | every `GET`, and the `validate` POSTs |
| `author` | + create, replace and delete drafts |
| `publisher` | + publish a draft, deprecate a component, publish and deprecate a catalogue version, `POST /components`, `DELETE /components/{name}` |
| `admin` | everything, including `GET /metrics` and `GET /api/v1/audit` |

Failures use the normal error body:

* `401 unauthenticated`: no key or an unknown key; `WWW-Authenticate: Bearer realm="a2ui-catalog"` (plus `error="invalid_token"` for an unknown key).
* `403 forbidden`: the key is valid but its role is too low; the body has `required_role` and the detail names it.

Authentication is checked before the request body is read, so an unauthenticated client learns nothing from validation errors.
In `writes` mode an unknown or missing key on an open (read) route is ignored. A path the service does not know is treated fail-closed:
`all` mode asks for a key, `writes` mode asks for one on any non-read method.

**Fail closed.** `writes` or `all` with no valid key (unset, empty, unreadable file, bad JSON, bad role, short key, duplicates)
refuses to start with `AuthConfigError`; the service never falls back to open. A key file readable by group or others logs a warning.

**Key rotation** (no hot reload; keys are read at startup). Add the new key beside the old one, restart, switch clients, remove the
old key, restart. Each restart is a few hundred milliseconds of downtime on a single instance.

**Disabled mode** is for local development and trusted networks only: all routes including `/metrics` and the audit log are open.
Writes are still audited, with the actor `anonymous`.

## 3. Audit log

Every write attempt is appended to `CATALOG_AUDIT_FILE` as one JSON object per line. A write is: publish catalogue version, deprecate version,
create/replace/delete draft, publish component, deprecate component, `POST /components`, `DELETE /components/{name}` (explicit and legacy paths).
Reads and `validate` are not audited.

```json
{"ts":"2026-12-02T12:05:20.114Z","request_id":"aa30617cd73d426692c2ca1157f4a220","actor":{"name":"ci-publisher","role":"publisher"},
 "client":"10.0.0.7","method":"POST","path":"/api/v1/catalogs/arka/versions","action":"version.publish","catalog":"arka",
 "target":{"name":null,"version":"1.3.0"},"content_sha256":"39577a0a...","request_sha256":"e3b0c442...","outcome":"success","status":201}
```

| Field | Meaning |
|---|---|
| `ts` | UTC, millisecond precision |
| `request_id` | The `X-Request-ID` of the request (the same id is in the response and the access log) |
| `actor` | Configured key `name` and `role`; `anonymous` when authentication is disabled or the caller was not identified. Never the key |
| `client` | Peer address (the proxy's address behind a proxy; forwarded headers are not trusted) |
| `action` | `version.publish`, `version.deprecate`, `draft.create`, `draft.update`, `draft.delete`, `component.publish`, `component.deprecate`, `component.register`, `component.delete` |
| `catalog` | The catalogue slug (`default` for the legacy paths) |
| `target` | `name` and/or `version`: from the path, else the request body, else the response (a version published without a number) |
| `content_sha256` | The hash of what the write produced when the API reports one (a catalogue version's sha256) |
| `request_sha256` | sha256 of the request body bytes, when there was a body |
| `outcome`, `status` | `pending` (status null), `success` (2xx), `denied` (401, 403, 413, 429), `conflict` (409), `error` (any other 4xx/5xx) |

**Write protocol and failure behaviour (decision 53).** A change cannot be undone when its record fails to write, and failing the response
after the commit would make clients retry something that happened. So:

1. After authorisation, the rate limit and the body-size check, a `pending` record is written and `fsync`ed **before the handler runs**.
   If that fails the request is refused with `500 audit_unavailable` and **nothing is changed**.
2. The handler runs. Afterwards the final record (same `request_id`, final `outcome` and `status`) is appended.
3. If the final record fails, the committed response is returned unchanged with the header `X-Audit-Incomplete: true`, an ERROR is logged with the
   request id and action, `catalog_audit_failures_total{phase="final"}` moves and `/ready` turns 503 if the cause persists. The `pending` record is the trace.
4. A refused attempt (`denied`) writes one record; if even that fails the 401/403/413/429 is still returned (nothing changed).

A `pending` record without a final record means the process stopped between steps 1 and 2 (or step 3 happened): check the stores for that `request_id`.

**File format guarantees.** One `os.write` of the whole line under a lock with `O_APPEND`, then `fsync`: concurrent requests never interleave, an
acknowledged record survives a crash. If a crash left a final line without its newline, the next append starts on a new line. When reading, a line
that is not a JSON object is skipped and counted (`corrupt_lines`, `corrupt_line_numbers`); the service never repairs or truncates the file.

**`GET /api/v1/audit`** (admin) returns records oldest first with the filters `catalog`, `actor` (name), `outcome`, `action`, `since` (ISO 8601; no offset = UTC),
`limit` (1-1000, default 100) and `cursor` (the `next_cursor` of the previous page, a line number). It scans the file linearly, so rotate it (below) rather than letting it grow without bound.

**Rotation and retention.** The service holds no file handle between writes (it opens, appends, closes), so rotating needs no signal:
`mv audit.jsonl audit-$(date +%F).jsonl` (or `logrotate` with `create`; `copytruncate` is not needed) and the next write creates a new file.
Ship rotated files to write-once storage and keep them as long as your change-control policy requires; the service never deletes them. Rotation
makes `GET /api/v1/audit` show only the current file.

## 4. Caching (ETag, Cache-Control)

Responses to `GET` carry a **strong `ETag`**; `If-None-Match` (a list, `W/` prefixes and `*` accepted) gets `304` with no body and the same validators.

| Resource | `ETag` | `Cache-Control` |
|---|---|---|
| Live catalogue document (`GET /catalogs/{c}`, `/catalog`) | the quoted sha256 of the document = the quoted `X-Catalog-Sha256` | `no-cache` (revalidate) |
| Version snapshot resources (`/versions/{v}/components`, `/components/{name}`, `/schema`, `/instructions`) | the quoted snapshot sha256 (`X-Catalog-Sha256`) | `public, max-age=31536000, immutable` |
| Version record (`/versions/{v}`) | the quoted sha256; `"<sha256>-deprecated"` once deprecated | `no-cache` (its `status` can change once) |
| Other live reads (components, schema, instructions, versions list, drafts, history, catalogue list) | quoted sha256 of the body | `no-cache` |
| Writes, `validate`, all errors, `/health`, `/ready`, `/metrics`, audit | none | `no-store` |

* `CATALOG_LIVE_MAX_AGE_SECONDS=N` turns the live `no-cache` into `max-age=N` (accepting that a registration is invisible to a cache for up to N seconds).
* With authentication enabled every response has `Vary: Authorization, X-API-Key`; in `all` mode `public` becomes `private` so a shared cache never serves a keyed response to someone else.
* The same ETag value can appear on different URLs of one snapshot (each is a different representation, compared per URL). Bodies and `X-Catalog-*` headers are exactly SPR 1's.
* The version record is not `immutable` on purpose: a consumer that cached it for a year would never see a deprecation. The snapshot content is.

Consumer guidance: [consuming-the-api.md](consuming-the-api.md#authentication-etag-and-pinned-snapshots).

## 5. Health, readiness, metrics, request ids, logs

* `GET /health`: liveness; always 200 while the process runs.
* `GET /ready`: **200** only when the catalogues are loaded and build, the component and version store files still parse and validate, and the data directory
  and audit location are writable. Otherwise **503** `{"status":"not_ready","reasons":[{"check","detail"}]}` with generic reasons (no paths: the endpoint needs no key). Checks:
  `catalogues`, `stores`, `data_dir`, `audit`. Stores are re-validated only when a file's size or mtime changed. Startup still refuses on a corrupt store (SPR 1); `/ready` catches damage that happens later.
  Use `/health` for liveness and `/ready` for readiness and for the container health check.
* `GET /metrics` (admin; open when authentication is disabled): Prometheus text format, stdlib only.
  Counters: `catalog_http_requests_total{method,route,status}` (route is the template, `unmatched` otherwise), `catalog_auth_failures_total{reason=missing|invalid|forbidden}`,
  `catalog_publishes_total{kind=catalogue_version|component}`, `catalog_conflicts_total`, `catalog_audit_writes_total{phase=pending|final|denied}`,
  `catalog_audit_failures_total{phase}`, `catalog_rate_limited_total`, `catalog_body_too_large_total`, `catalog_unhandled_errors_total`.
  Histogram: `catalog_http_request_duration_seconds{method,route}`. Gauges: `catalog_catalogues`, `catalog_versions{catalog}`, `catalog_components{catalog}`, `catalog_ready`.
  Counters are per process and reset on restart. **Recommended deployment: bind the service (or route `/metrics`) on an internal network and scrape it with an admin key; do not expose `/metrics` publicly.**
* `X-Request-ID` is on every response. A well-formed inbound value (1-128 characters of `A-Za-z0-9._-`) is kept, otherwise a 32-hex id is generated. It appears in the audit log, the access log and in the body of every error produced by SPR 2
  (401, 403, 413, 429, 5xx, `/ready` 503). Errors that existed before SPR 2 keep their exact body (decision 52) and carry the id in the header.
* Access log: logger `a2ui.access`, one JSON object per request (`ts`, `request_id`, `method`, `path` without query string, `route`, `status`, `duration_ms`, `bytes`, `actor`, `role`, `client`).
  No headers, bodies or keys. `/health` and `/ready` log at DEBUG. The `a2ui` logger gets a stderr handler (message only) on startup; replace or add handlers on it to ship the lines. `CATALOG_ACCESS_LOG=false` silences it.

## 6. Failure handling

| Situation | Response | Notes |
|---|---|---|
| Unhandled exception | `500 internal_error`, `request_id`, no stack or message | details in the `a2ui.error` log |
| `StoreCorruptedError` outside a handled path | `500 store_corrupted` | |
| Other store error or `OSError` (disk full, read-only, unreadable) outside a handled path | `503 store_unavailable` | writes already map their own failures to `500 persistence_error` with nothing changed, as in SPR 1 |
| Audit log unavailable before a write | `500 audit_unavailable` | nothing changed |
| Body larger than `CATALOG_MAX_BODY_BYTES` | `413 payload_too_large` | checked from `Content-Length` and while streaming; audited as `denied` for writes |
| Write rate limit exceeded | `429 rate_limited` + `Retry-After` | in-memory sliding window per process; per key name, or per client IP when anonymous (behind a proxy that is the proxy's address) |
| Data or audit directory unwritable | `/ready` 503; writes fail as above | reads keep working |

CORS: no headers by default. `CATALOG_CORS_ORIGINS` allows `GET, POST, PUT, DELETE` and the headers `Authorization, X-API-Key, Content-Type, If-None-Match, X-Request-ID` from the listed origins and exposes
`ETag, X-Request-ID, Retry-After, X-Catalog-*`. Preflights are answered before authentication; actual requests are authenticated as usual (a browser can read a 401). Prefer same-origin access through your proxy; never put an admin key in browser code.

## 7. Storage, backup and restore

Files in `CATALOG_DATA_DIR`:

| File | Content |
|---|---|
| `custom_components.json`, `custom_components.<catalog>.json` | API-registered components, drafts and their revision history, per catalogue |
| `catalog_versions.<catalog>.json` | Published catalogue versions (immutable snapshots with sha256) |
| `audit.jsonl` | Audit log (unless `CATALOG_AUDIT_FILE` moves it) |

* **Backup**: the stores are replaced atomically (temp file, fsync, `os.replace`), so copying the files at any moment gives a consistent file each; copy them all in one pass.
  `cp -a data/ backup-$(date +%F)/` (or a volume snapshot) is enough. Back up the audit log with the stores; it is append-only, so incremental copies work.
* **Restore**: stop the service, put the files back (keep the audit log's newer lines if you have them), start it. Startup validates every file, including each version's hash against its snapshot.
* **Corrupted-store procedure.** A corrupt store stops startup with a message naming the file and the reason (never rewritten, so nothing is lost); `/ready` reports damage that appears while running.
  1. Keep the broken file: `cp custom_components.arka.json /safe/place/`.
  2. Fix it by hand if the cause is obvious, or restore the last backup. For a version store the check includes `sha256` of each stored document: a hand-edited snapshot is refused, by design.
  3. Only if nothing can be recovered, move the file aside to start with an empty store (published versions and revisions in it are then gone: that is why you backed them up).
  4. Start the service and confirm `GET /ready` is 200 and `GET /api/v1/catalogs/{c}/versions` lists what you expect.
* **Single instance only.** There is no cross-process locking. Run exactly one process (one uvicorn worker, one container replica) per data directory; two processes can lose each other's writes,
  and the in-memory rate limit and metrics are per process. For high availability put a second, read-only copy behind your own routing, or move the stores to a database (out of scope here).
* **File-store constraints.** The data directory must be on a local, `fsync`-honouring file system (no NFS without strict semantics); the whole store is rewritten on every change, which is fine for hundreds of components, not for millions;
  the audit log is scanned linearly by `GET /api/v1/audit`.

## 8. Deployment

`Dockerfile` (repository root) builds a non-root image (uid 10001) with no secrets, one writable volume `/var/lib/a2ui-catalog`, and a health check on `/ready`.
`docker-compose.example.yml` shows a hardened run (read-only root, no capabilities, keys as a mounted secret, loopback port). Terminate TLS in a proxy in front: the service speaks plain HTTP and
API keys are bearer credentials that must not cross an untrusted network unencrypted. Run one replica. Verification status of both files is in [spr2-implementation-report.md](spr2-implementation-report.md).

```bash
docker build -t a2ui-catalog-service .
docker run -d -p 127.0.0.1:8000:8000 -v catalog-data:/var/lib/a2ui-catalog \
  -e CATALOG_AUTH_MODE=writes -e CATALOG_AUTH_KEYS_FILE=/run/secrets/keys -v "$PWD/keys.json:/run/secrets/keys:ro" a2ui-catalog-service
```

### Bootstrapping a new environment (published versions are state, not code)

Published catalogue versions live in `catalog_versions.<catalog>.json` in the data volume. **They are not in the image or the repository** (`data/` is git-ignored and
docker-ignored). A service started on an empty volume has no published versions: `GET /api/v1/catalogs/arka/versions` is empty and a consumer pinned to
`1.3.0` gets `404 catalog_version_not_found`. Before pointing consumers at a new environment, restore the version stores from the environment they came from
(or from a backup), then check the hashes against the consumers' locks:

```bash
docker volume create catalog-data
docker run --rm -v catalog-data:/d -v "$PWD/data":/src:ro alpine sh -c \
  'cp /src/catalog_versions.*.json /src/custom_components*.json /d/ && chown -R 10001:10001 /d && chmod 600 /d/*.json'
# start the service on that volume, then for every pinned version:
curl -s http://127.0.0.1:8000/api/v1/catalogs/arka/versions/1.3.0 | python3 -c 'import sys,json; print(json.load(sys.stdin)["sha256"])'
```

Prefer the verified restore tool to a raw copy. It loads the backup through the normal store loader (a hand-edited snapshot or a duplicate version is refused), merges only
the versions the target lacks, refuses a version the target holds with different content, is idempotent and writes atomically as the service user. Run it with the service **stopped**: a running service keeps its versions in memory and rewrites the whole file on its next publish or deprecation, which would drop what the tool added. If a version's status differs (the backup says deprecated, the target says published) the target's is kept and the tool says so.

```bash
docker run --rm -v catalog-data:/var/lib/a2ui-catalog -v "$PWD/data":/backup:ro a2ui-catalog-service:<tag> \
  python -m app.ops.restore --from /backup/catalog_versions.arka.json --slug arka          # add --dry-run to only report
```

Exit status 0 is done or nothing to do, 1 refused (nothing written), 2 usage error. Custom-component stores (`custom_components*.json`) are still restored by copying (see above).

The files must be owned by uid 10001 with mode 600 (a root-owned 600 file makes startup fail with a permission error). Verified in the audit: a restored volume served
`1.3.0`, `1.5.0` and `1.9.0` with the same sha256 as ARKA's lock files, and a fresh volume returned 404 for the older pins ([production-readiness-audit.md](production-readiness-audit.md)).

## 9. Upgrade and rollback

* **Upgrade**: back up the data directory, deploy the new image or code, restart, check `/ready`, then `GET /api/v1/catalogs/{c}/versions` and a known `sha256`. Store formats are unchanged by SPR 2 (the audit log is a new file).
* **From SPR 1**: with no new setting the service is open exactly as before; the only visible changes are the new response headers (`X-Request-ID`, `ETag`, `Cache-Control`, and `Vary` with auth), the new routes (`/ready`, `/metrics`, `/api/v1/audit`) and a new `audit.jsonl` in the data directory.
  Enable authentication when clients have their keys: start with `writes`, move to `all` later.
* **Rollback**: stop, redeploy the previous version, start. SPR 1 reads the same stores and ignores `audit.jsonl`. Nothing needs migrating. A rollback past SPR 1 is covered in [versioning.md](versioning.md).

## 10. Security model and known limitations

* Authentication is shared-secret API keys with four cumulative roles, enforced for every route by one table (`app/security/policy.py`); a test fails if a route is missing from it. There are no users, sessions, per-catalogue permissions or key expiry; a key is valid until removed and the service restarted.
* Keys travel as bearer credentials: use TLS in front. Keys in `CATALOG_AUTH_KEYS` appear in the process environment; use a mounted file (mode 600) or digests.
* `disabled` mode is fully open, including audit and metrics. `writes` mode leaves reads and `validate` open (catalogue content is considered public to its consumers).
* The rate limit and metrics are in memory and per process; the limiter keys anonymous clients by peer IP, which is the proxy's address behind a proxy (forwarded headers are deliberately not trusted).
* Brute-force protection is the rate limit on writes only; failed authentication on reads is not throttled. Use long random keys (24+ random bytes).
* The audit log is append-only by convention, not tamper-proof: protect the file with permissions and ship rotated files to write-once storage. Its `pending` + final design records intent before the change; a crash in between leaves a `pending` record without an outcome.
* ETags are strong validators; they are not a signature. Consumers that need integrity should check the snapshot `sha256` against the document they received (see the hash rules in [versioning.md](versioning.md)).
* No executable code is accepted or served; the service makes no LLM calls.
