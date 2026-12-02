# ARKA fixtures (test data, copied verbatim)

Copied unmodified from the ARKA repository (`contracts/fixtures/anl/`), read-only:

| file | sha256 (first 16) |
|---|---|
| a2ui-v1-messages.json | 1d6c522ec75d4a32 |
| a2ui-v1-follow-ups.json | e7ab3df30715078e |
| a2ui-v1-composed.json | 80eb74dcfc9e92be |

The ARKA catalogue contract the service serves is `app/catalogs/arka/contract/a2ui-analytics-catalog.v1.json`
(sha256 first 16: 2d8ed82e259e64e3, from `contracts/registry/a2ui-analytics-catalog.v1.json`).
Each top-level key (other than `$comment`) is one complete A2UI message set; the tests send every one, unchanged
(including `createSurface.catalogId`), to the ARKA catalog.
