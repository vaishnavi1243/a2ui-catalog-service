"""SPR 2 with authentication disabled behaves as SPR 1: same bodies, same X-Catalog-* headers, only the new headers added."""

from __future__ import annotations

import json
from pathlib import Path

from app.catalog.hashing import sha256_of
from tests.spr2_support import P, make_client

GOLDEN = Path(__file__).parent / "golden"
NEW_HEADERS = {"x-request-id", "etag", "cache-control", "vary"}
SPR1_HEADERS = {"content-type", "content-length", "x-catalog-slug", "x-catalog-id", "x-catalog-version", "x-catalog-sha256"}


def test_default_mode_adds_only_the_new_headers(tmp_path):
    client, *_ = make_client(tmp_path)
    for url in (f"{P}", "/api/v1/catalog", f"{P}/components", f"{P}/schema", "/health"):
        names = set(client.get(url).headers)
        assert names <= SPR1_HEADERS | NEW_HEADERS and "vary" not in names, (url, names - SPR1_HEADERS - NEW_HEADERS)


def test_live_arka_and_default_documents_are_byte_identical_to_the_goldens(tmp_path):
    client, *_ = make_client(tmp_path)
    arka = client.get("/api/v1/catalogs/arka")
    assert arka.json() == json.loads((GOLDEN / "arka_catalog_1_4_0.json").read_text())
    assert sha256_of(arka.json()) == "b0a0dd556af87aa6c0113fe0c38b347e61ecb35af485b29bae606d7ea898ebe9" == arka.headers["x-catalog-sha256"]
    assert (arka.headers["x-catalog-slug"], arka.headers["x-catalog-id"], arka.headers["x-catalog-version"]) == ("arka", "urn:arka:catalog:analytics:1.4.0", "1.4.0")
    default = client.get("/api/v1/catalog")
    assert default.json() == json.loads((GOLDEN / "default_catalog_served.json").read_text())
    assert default.headers["x-catalog-slug"] == "default" and default.headers["x-catalog-version"] == "0.1.0"
    # the bytes on the wire are the framework's own compact JSON, unchanged by the operational layer
    assert arka.content == json.dumps(arka.json(), ensure_ascii=False, separators=(",", ":")).encode()


def test_validation_failures_are_still_200_results_and_sizes_are_not_limited_at_default(tmp_path):
    client, *_ = make_client(tmp_path)
    r = client.post(f"{P}/validate", json={"component": {"id": "k", "component": "Text", "bogus": 1}})
    assert r.status_code == 200 and r.json()["valid"] is False
    assert client.post(f"{P}/validate", content=b"x" * 100_000, headers={"content-type": "application/json"}).status_code == 422
