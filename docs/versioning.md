# Versioning and compatibility

## Contents

1. [Versions in play](#versions-in-play)
2. [Immutable catalogue versions](#immutable-catalogue-versions) (SPR 1): publish, hash, retrieve, validate, deprecate
3. [Custom component lifecycle](#custom-component-lifecycle) (SPR 1): draft, publish, deprecate, history
4. [Compatibility promises](#compatibility-promises-for-api-consumers) and protocol considerations

## Versions in play

| What | Where | Meaning |
|---|---|---|
| **A2UI protocol version** | `protocolVersion` in the catalog, config `protocol_version` (`"1.0"`) | The A2UI spec the catalog and validators follow. Currently v1.0 only. |
| **Catalog version** | `x-catalogService.catalogVersion`, `CATALOG_CATALOG_VERSION` | Version of *this service's* catalog contents. Bump when components change. |
| **Component version** | `ComponentDefinition.version` | Per component. Standard components carry the protocol version; custom ones carry their own semver. |
| **API version** | URL prefix `/api/v1` | The REST contract. |
| **Published catalogue version** | `POST /catalogs/{catalog}/versions` | A frozen, immutable copy of the catalogue document under a SemVer, identified by its sha256. |
| **Component revision** | `GET /catalogs/{catalog}/components/{name}/history` | One immutable published (name, version) of an API-managed component. |

## Immutable catalogue versions

Every catalog (`default`, `arka`, or any other the hub serves) can publish versions of itself. Nothing in this section is specific to one
catalogue: the identity (`catalogId`, `protocolVersion`, components) is read from the document being frozen.

### The hash

`sha256` (lowercase hex) of the **whole served document**, including `x-catalogService`, serialised as compact JSON (no spaces), object
keys sorted at every level, UTF-8, non-ASCII not escaped. For documents of strings, booleans, null, integers, arrays and objects this is
exactly

```python
hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
```

and it equals `hashCatalogue` of ARKA's `@arka/a2ui-catalog`. The hash is **never stored inside the document** (it would change the
hash). It is returned beside it: the `sha256` field of a version, and the `X-Catalog-Sha256` response header (also on the live
`GET /catalogs/{catalog}`, where it is the hash of the body returned).

Python and JavaScript disagree on a few corner cases; `app/catalog/hashing.py` follows JavaScript and refuses what cannot agree:

| Case | Python `json.dumps` | This service | JavaScript (ARKA) |
|---|---|---|---|
| Key order, characters above U+FFFF against U+E000..U+FFFF | code point | UTF-16 code unit | UTF-16 code unit |
| `1.0`, `-0.0`, `1e16`, `1e-7` | `1.0`, `-0.0`, `1e+16`, `1e-07` | `1`, `0`, `10000000000000000`, `1e-7` | same as this service |
| Integer beyond +/-(2^53-1) | exact | **rejected** (`CanonicalizationError`) | rounded |
| NaN, Infinity | written | **rejected** | ARKA throws |
| Lone surrogate in a string | fails to encode | **rejected** | escaped |

The live documents contain none of these, so their hash is the plain `json.dumps` rule. `tests/test_spr1_hash.py` runs the same corpus
(non-ASCII, emoji, combining marks, astral characters, control escapes, integers, floats, `-0`, booleans, nulls, empty containers, key
permutations, the live `arka` and `default` documents) through this service and through ARKA's own TypeScript in Node and compares
canonical forms and hashes; it also runs ARKA's `verifyAgainstPin` on the served `arka` document. The `arka` 1.3.0 document is
pinned by hash `39577a0acfbfe4dcd6573460df76a8d4b470ad80f6193d2943ede819e4da8bc8` and by a byte-for-byte golden copy of what the service
served before versions existed.

### Endpoints (explicit form `/api/v1/catalogs/{catalog}/...` only)

| Method and path | Result |
|---|---|
| `POST /versions` body `{"version"?, "notes"?}` | Freezes the live document and the definitions behind it. **201** new; **200** same version, same hash (idempotent); **409 `catalog_version_immutable`** same version, other hash (body has `existing_sha256` and `offered_sha256`); **422** invalid SemVer; **500** `persistence_error`. |
| `GET /versions` | `{catalog: {slug, catalog_id}, latest, versions: [{version, status, sha256, published_at, protocol_version, component_count, notes}]}` in SemVer order. `latest` is the highest version that is not deprecated. |
| `GET /versions/{version}` | The record with `document` and `deprecation`; headers `X-Catalog-Id`, `X-Catalog-Version`, `X-Catalog-Sha256`. 404 `catalog_version_not_found`. |
| `GET /versions/{version}/components`, `/components/{name}`, `/schema`, `/instructions` | Same shapes as the live routes, from the snapshot. |
| `POST /versions/{version}/validate` | Same body and result as live `/validate`, against the snapshot. |
| `POST /versions/{version}/deprecate` body `{"reason"}` | Status `deprecated`; hash and document unchanged; still retrievable and valid. 404; **409 `catalog_version_already_deprecated`**. |

The version defaults to the catalogue's own `catalogVersion` (arka: `1.3.0`). An explicit `version` sets
`x-catalogService.catalogVersion` in the frozen document (the `catalogId` never changes), so a published version always says what it is.
Published versions are append-only: there is no update and no delete. A catalogue that changed after publishing `1.3.0` cannot
republish `1.3.0`; publish `1.3.1` (or higher). SemVer 2.0.0 precedence is used for ordering (pre-releases below the release,
numeric before alphanumeric identifiers, build metadata ignored except to break ties).

### Store

`data/catalog_versions.<catalog>.json`, `{"format_version": 1, "versions": [{version, status, sha256, published_at, protocol_version,
catalog_id, notes, deprecation, document, definitions}]}`, written atomically (temp file, fsync, `os.replace`) under a lock; created
by the first publish. On startup each record is checked: its document must hash to its `sha256`, its `catalogVersion` must equal its
version, versions must be unique. Anything else raises `StoreCorruptedError` and the service refuses to start; the file is never reset.
Restore from a backup (published versions are not regenerated). Single service instance only, like the component store.

## Custom component lifecycle

API-managed components (not standard, not developer-defined) go `draft` -> `published` -> `deprecated`.

| Method and path | Result |
|---|---|
| `POST /components` | Unchanged: validates, creates **and publishes** in one step (201, 409, 422, 500). Also records revision history, and refuses (409 `component_version_immutable`) a name and version published before with other content. |
| `POST /drafts` (body of `POST /components`), `GET /drafts`, `GET /drafts/{name}`, `PUT /drafts/{name}`, `DELETE /drafts/{name}` | Stored, **not** in the catalogue, `/components`, `/schema`, `/instructions` or `/validate`. One draft per name. A name equal to a published API component needs a higher `version` (409 `component_version_not_higher`); a built-in name is 409 `component_exists`. |
| `POST /drafts/{name}/publish` | Validates exactly like `POST /components` (examples included), makes it live, appends an immutable revision, consumes the draft. 201; 200 when the live component already has that version and identical content; 409 `component_version_immutable` / `component_version_not_higher`. |
| `POST /components/{name}/deprecate` body `{"reason", "replaced_by"?}` | Stays in the catalogue and validates; `x-catalogService.components.<Name>` gets `deprecated: true` and `deprecation`; `/instructions` marks it. 403 `component_read_only` for standard and developer components; 409 `component_already_deprecated`; 422 `invalid_replacement`. |
| `GET /components/{name}/history` | `[{version, status, sha256, published_at, deprecated_at, deprecation}]`, SemVer order; kept after the component is deleted. `sha256` is over the canonical JSON of the definition (deprecation notice excluded). |
| `GET /components/{name}/versions/{version}` | That revision's metadata and the definition it froze. |

Deprecation touches the live document of that catalogue only for a deprecated API component, so the `arka` document (whose components
are all developer-defined) cannot change through it. Editing or deleting a draft never alters a published revision or the live
catalogue. Store `custom_components[.<catalog>].json` is `format_version` 2 (`components`, `drafts`, `history`); a format 1 file loads
with every component published (its history is synthesised from the definitions) and is upgraded by the next write; an empty store keeps
the minimal format 1 shape. All writes are all-or-nothing.

## Compatibility promises (for API consumers)

* Within `/api/v1`, changes are additive: new fields, new optional query/body parameters, new error `code` values and
  new components. Clients must ignore unknown fields and tolerate unknown `code` values.
* A removed or renamed field, a changed status code or a changed meaning requires `/api/v2`.
* `x-catalogService` is a non-protocol vendor extension; do not feed it to a strict A2UI consumer that rejects unknown keys
  (strip it first) and do not rely on its layout beyond what the OpenAPI schema documents for the component endpoints.
* Validation can become stricter when the underlying SDK does (see below). Treat a new `sdk_*` or `invalid_*` code on
  previously accepted input as a protocol-conformance fix, not an API break.

## Protocol compatibility considerations

* **A2UI v1.0 is a release candidate upstream.** The service pins `a2ui-core>=0.7.1,<0.8` (resolved in `requirements.txt`).
  Upgrading the SDK can change schemas and validation results; run the test suite and diff `GET /catalog` before shipping.
* **Standard components are never copied.** They come from the SDK's `BasicCatalog("1.0")`, verified identical to the
  published `a2ui.org/specification/v1_0` catalog (ignoring enum ordering). Tests assert they are unmodified.
* **v1.0 differs from v0.9 / v0.8:** data binding is `{"@path": ...}`, function calls use `@call`, component ids must be UAX #31
  identifiers. v0.8/v0.9 payloads are rejected (`invalid_version`); there is no downgrade path.
* **Custom component evolution:** bump `ComponentDefinition.version` and the catalog version when you change a schema.
  Making a property required, removing one or narrowing a type breaks agents/renderers using the old shape; adding an
  optional property does not. Because the catalog is generated, consumers always see the current definition at
  `GET /catalog`; to keep an old definition addressable, publish a catalogue version (`POST /versions`) and component revisions are kept in
  `GET /components/{name}/history`.
* **`catalogId`** identifies the catalog to renderers. Changing `CATALOG_CATALOG_ID` is a breaking change for any
  renderer that matches on it.
* **Self-contained catalog:** the generated document inlines the basic components rather than referencing the official
  catalog by `$ref`, so it validates offline but does not automatically track upstream basic-catalog changes (SDK upgrade required).

## Known limits

See the implementation report and README for what is not verified (rendering in a real frontend, a full upstream
conformance suite, behaviour on SDK versions other than the pinned one).
