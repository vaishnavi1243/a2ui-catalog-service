"""SPR 2: ETag/Cache-Control, request ids, access log, body limit, rate limit, error handler, CORS, OpenAPI, policy coverage."""

from __future__ import annotations

import hashlib
import json
import logging
import os

import pytest

from app.catalog.hashing import sha256_of
from app.catalog.store import StoreCorruptedError, StoreError
from tests.spr2_support import KEYS, P, bearer, card, make_client

ARKA_HASH = "b0a0dd556af87aa6c0113fe0c38b347e61ecb35af485b29bae606d7ea898ebe9"
IMMUTABLE = "public, max-age=31536000, immutable"


# ---- ETag / Cache-Control -------------------------------------------------------------------------------
def test_arka_document_hash_still_holds_and_etag_is_the_quoted_sha256(tmp_path):
    client, *_ = make_client(tmp_path)
    r = client.post("/api/v1/catalogs/arka/versions", json={})
    assert r.json()["sha256"] == ARKA_HASH
    live = client.get("/api/v1/catalogs/arka")
    assert live.headers["x-catalog-sha256"] == ARKA_HASH == sha256_of(live.json())
    assert live.headers["etag"] == f'"{ARKA_HASH}"' == f'"{live.headers["x-catalog-sha256"]}"'
    assert live.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("url", ["/api/v1/catalogs/default", "/api/v1/catalogs/arka", "/api/v1/catalog"])
def test_etag_equals_x_catalog_sha256_for_every_live_catalogue(tmp_path, url):
    client, *_ = make_client(tmp_path)
    r = client.get(url)
    assert r.headers["etag"] == '"' + r.headers["x-catalog-sha256"] + '"' and r.headers["x-catalog-sha256"] == sha256_of(r.json())


def test_version_resources_carry_the_snapshot_sha256_and_are_immutable(tmp_path):
    client, *_ = make_client(tmp_path)
    sha = client.post("/api/v1/catalogs/arka/versions", json={}).json()["sha256"]
    base = "/api/v1/catalogs/arka/versions/1.4.0"
    for suffix in ("", "/components", "/components/KpiCard", "/schema", "/instructions"):
        r = client.get(base + suffix)
        assert r.status_code == 200 and r.headers["etag"] == f'"{sha}"' and r.headers["x-catalog-sha256"] == sha, suffix
        expected = "no-cache" if suffix == "" else IMMUTABLE  # the record's status can change once (deprecation)
        assert r.headers["cache-control"] == expected, suffix
        again = client.get(base + suffix, headers={"If-None-Match": f'"{sha}"'})
        assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == f'"{sha}"', suffix
        assert again.headers["x-catalog-slug"] == "arka" and again.headers["x-catalog-sha256"] == sha, suffix
    assert client.get(base, headers={"If-None-Match": '"other"'}).status_code == 200
    assert client.get(base, headers={"If-None-Match": f'"other", W/"{sha}"'}).status_code == 304
    assert client.get(base, headers={"If-None-Match": "*"}).status_code == 304


def test_deprecation_changes_the_record_etag_but_not_the_snapshot_etag(tmp_path):
    client, *_ = make_client(tmp_path)
    sha = client.post(f"{P}/versions", json={"version": "1.0.0"}).json()["sha256"]
    before = client.get(f"{P}/versions/1.0.0")
    schema_before = client.get(f"{P}/versions/1.0.0/schema")
    client.post(f"{P}/versions/1.0.0/deprecate", json={"reason": "r"})
    after = client.get(f"{P}/versions/1.0.0")
    assert before.headers["etag"] == f'"{sha}"' and after.headers["etag"] == f'"{sha}-deprecated"'
    assert client.get(f"{P}/versions/1.0.0", headers={"If-None-Match": before.headers["etag"]}).status_code == 200  # stale validator -> fresh body
    assert client.get(f"{P}/versions/1.0.0/schema").headers["etag"] == schema_before.headers["etag"] and \
        client.get(f"{P}/versions/1.0.0/schema").headers["cache-control"] == IMMUTABLE  # deprecated versions stay immutable resources


def test_live_resources_revalidate_and_etag_follows_the_content(tmp_path):
    client, *_ = make_client(tmp_path)
    for url in (f"{P}/components", f"{P}/components/Text", f"{P}/schema", f"{P}/instructions", f"{P}/versions", "/api/v1/catalogs", f"{P}/drafts", "/api/v1/catalog/components"):
        r = client.get(url)
        assert r.headers["cache-control"] == "no-cache", url
        assert r.headers["etag"] == '"' + hashlib.sha256(r.content).hexdigest() + '"', url
        assert client.get(url, headers={"If-None-Match": r.headers["etag"]}).status_code == 304, url
    first = client.get(f"{P}/components").headers["etag"]
    client.post(f"{P}/components", json=card("Etagged"))
    second = client.get(f"{P}/components")
    assert second.headers["etag"] != first and client.get(f"{P}/components", headers={"If-None-Match": first}).status_code == 200
    assert client.get(f"{P}/components?q=text").headers["etag"] != second.headers["etag"]  # per-URL, follows the body


def test_live_max_age_setting(tmp_path):
    client, *_ = make_client(tmp_path, live_max_age_seconds=30)
    assert client.get(f"{P}/components").headers["cache-control"] == "public, max-age=30"
    assert client.get(f"{P}").headers["cache-control"] == "public, max-age=30"
    assert client.get(f"{P}/versions/1.0.0").status_code == 404  # errors are never cached
    client.post(f"{P}/versions", json={"version": "1.0.0"})
    assert client.get(f"{P}/versions/1.0.0/schema").headers["cache-control"] == IMMUTABLE


def test_writes_errors_validate_health_audit_and_metrics_are_no_store(tmp_path):
    client, *_ = make_client(tmp_path)
    assert client.post(f"{P}/versions", json={}).headers["cache-control"] == "no-store"
    assert client.post(f"{P}/drafts", json=card("Nc")).headers["cache-control"] == "no-store"
    assert client.delete(f"{P}/drafts/Nc").headers["cache-control"] == "no-store"
    assert client.get(f"{P}/components/Nope").headers["cache-control"] == "no-store"
    assert client.post(f"{P}/validate", json={"component": {"id": "k", "component": "Text", "text": "a"}}).headers["cache-control"] == "no-store"
    for url in ("/health", "/ready", "/metrics", "/api/v1/audit"):
        assert client.get(url).headers["cache-control"] == "no-store", url
    assert "etag" not in client.get("/health").headers and "etag" not in client.post(f"{P}/versions", json={}).headers


def test_vary_and_visibility_follow_the_auth_mode(tmp_path):
    off, *_ = make_client(tmp_path / "a", "disabled")
    assert "vary" not in off.get(f"{P}/components").headers
    writes, *_ = make_client(tmp_path / "b", "writes")
    r = writes.get(f"{P}/components")
    assert "Authorization" in r.headers["vary"]
    writes.post(f"{P}/versions", json={"version": "1.0.0"}, headers=bearer("publisher"))
    assert writes.get(f"{P}/versions/1.0.0/schema").headers["cache-control"] == IMMUTABLE  # reads are open: shared caches may keep it
    every, *_ = make_client(tmp_path / "c", "all")
    every.post(f"{P}/versions", json={"version": "1.0.0"}, headers=bearer("publisher"))
    r = every.get(f"{P}/versions/1.0.0/schema", headers=bearer("reader"))
    assert r.headers["cache-control"] == "private, max-age=31536000, immutable" and "Authorization" in r.headers["vary"]
    assert every.get(f"{P}/versions/1.0.0/schema", headers={**bearer("reader"), "If-None-Match": r.headers["etag"]}).status_code == 304
    assert every.get(f"{P}/versions/1.0.0/schema", headers={"If-None-Match": r.headers["etag"]}).status_code == 401  # a validator is not a credential


def test_etag_does_not_change_bodies(tmp_path):
    """The same documents with and without the operational layer's headers: bodies identical to the goldens."""
    client, *_ = make_client(tmp_path, "all")
    golden = json.loads((os.path.dirname(__file__) + "/golden/arka_catalog_1_4_0.json") and open(os.path.dirname(__file__) + "/golden/arka_catalog_1_4_0.json").read())
    r = client.get("/api/v1/catalogs/arka", headers=bearer("reader"))
    assert r.json() == golden and sha256_of(r.json()) == ARKA_HASH and r.headers["x-catalog-sha256"] == ARKA_HASH


# ---- request id, access log ----------------------------------------------------------------------------------
def test_request_id_on_every_response_including_errors_and_304(tmp_path):
    client, *_ = make_client(tmp_path)
    ids = set()
    for response in (client.get("/health"), client.get(f"{P}/components"), client.get(f"{P}/components/Nope"), client.get("/nope"),
                     client.post(f"{P}/validate", json={}), client.get(f"{P}/components", headers={"If-None-Match": "*"})):
        assert len(response.headers["x-request-id"]) == 32
        ids.add(response.headers["x-request-id"])
    assert len(ids) == 6
    assert client.get("/health", headers={"X-Request-ID": "caller-supplied-1"}).headers["x-request-id"] == "caller-supplied-1"
    assert client.get("/health", headers={"X-Request-ID": "x" * 200}).headers["x-request-id"] != "x" * 200


def test_pre_spr2_error_bodies_are_unchanged_and_new_errors_carry_the_request_id(tmp_path):
    client, *_ = make_client(tmp_path, "writes")
    r = client.get(f"{P}/components/Nope")
    assert set(r.json()) == {"detail", "code", "available"}  # SPR 1 shape: the id is in the header
    r = client.post(f"{P}/versions", json={})
    assert r.json()["request_id"] == r.headers["x-request-id"]


def test_access_log_is_structured_json_without_keys_bodies_or_query(tmp_path):
    client, *_ = make_client(tmp_path, "writes")
    lines = []

    class Capture(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler, logger = Capture(level=logging.DEBUG), logging.getLogger("a2ui.access")
    logger.addHandler(handler)
    old = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        client.get(f"{P}/components?q=SECRETQUERY", headers=bearer("reader"))
        client.post(f"{P}/drafts", json=card("LogMe"), headers=bearer("author"))
        client.get("/health")
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old)
    entries = [json.loads(line) for line in lines]
    assert [e["status"] for e in entries] == [200, 201, 200]
    first = entries[0]
    assert {"event", "ts", "request_id", "method", "path", "route", "status", "duration_ms", "bytes", "actor", "role", "client"} <= set(first)
    assert first["route"] == f"{P.replace('default', '{catalog}')}/components" and first["actor"] == "reader-user" and first["duration_ms"] >= 0
    blob = "\n".join(lines)
    assert "SECRETQUERY" not in blob and "LogMe" not in blob and all(k not in blob for k in KEYS.values())


def test_access_log_can_be_switched_off(tmp_path):
    client, *_ = make_client(tmp_path, access_log=False)
    lines = []

    class Capture(logging.Handler):
        def emit(self, record):
            lines.append(record)

    handler, logger = Capture(), logging.getLogger("a2ui.access")
    logger.addHandler(handler)
    try:
        client.get(f"{P}/components")
    finally:
        logger.removeHandler(handler)
    assert lines == []


# ---- body limit and rate limit ---------------------------------------------------------------------------------
def test_body_limit_413(tmp_path):
    client, settings, _ = make_client(tmp_path, max_body_bytes=2000)
    r = client.post(f"{P}/drafts", json={**card("Big"), "description": "x" * 3000})
    assert r.status_code == 413 and r.json()["code"] == "payload_too_large" and r.json()["request_id"] == r.headers["x-request-id"]
    assert client.post(f"{P}/validate", content=b"x" * 5000, headers={"content-type": "application/json"}).status_code == 413
    ok = client.post(f"{P}/drafts", json=card("Small"))
    assert ok.status_code == 201
    assert client.get("/metrics").text.count("catalog_body_too_large_total 2") == 1
    assert [r["status"] for r in __import__("tests.spr2_support", fromlist=["x"]).audit_records(settings) if r["outcome"] == "denied"] == [413]


def test_body_limit_without_content_length_chunked(tmp_path):
    client, *_ = make_client(tmp_path, max_body_bytes=1000)

    def chunks():
        for _ in range(5):
            yield b"x" * 400

    r = client.post(f"{P}/validate", content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_write_rate_limit_per_principal_with_retry_after(tmp_path):
    client, settings, _ = make_client(tmp_path, "writes", write_rate_limit=3, write_rate_window_seconds=60)
    now = [1000.0]
    client.app.state.ops.limiter._clock = lambda: now[0]
    pub = bearer("publisher")
    codes = [client.post(f"{P}/drafts", json=card(f"Rl{i}"), headers=pub).status_code for i in range(4)]
    assert codes == [201, 201, 201, 429]
    r = client.post(f"{P}/drafts", json=card("Rl9"), headers=pub)
    assert r.status_code == 429 and r.headers["retry-after"] == "60" and r.json()["code"] == "rate_limited" and r.json()["retry_after"] == 60
    assert client.post(f"{P}/drafts", json=card("Rl8"), headers=bearer("author")).status_code == 201  # another principal has its own budget
    assert client.get(f"{P}/components", headers=pub).status_code == 200  # reads are not limited
    now[0] += 61
    assert client.post(f"{P}/drafts", json=card("Rl7"), headers=pub).status_code == 201
    assert 429 in [x["status"] for x in __import__("tests.spr2_support", fromlist=["x"]).audit_records(settings) if x["outcome"] == "denied"]
    assert "catalog_rate_limited_total 2" in client.get("/metrics", headers=bearer("admin")).text


def test_rate_limit_is_off_by_default_and_keys_by_ip_when_anonymous(tmp_path):
    client, *_ = make_client(tmp_path)
    assert all(client.post(f"{P}/drafts", json=card(f"Of{i}")).status_code == 201 for i in range(12))
    client2, *_ = make_client(tmp_path / "b", write_rate_limit=1)
    assert [client2.post(f"{P}/drafts", json=card(f"Ip{i}")).status_code for i in range(2)] == [201, 429]


# ---- the error handler ---------------------------------------------------------------------------------------------
def test_unhandled_error_is_a_structured_500_without_internals(tmp_path, caplog):
    client, _, hub = make_client(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("secret-internal-detail /srv/app/x.py")

    hub.get("default").publish_version = boom
    with caplog.at_level(logging.ERROR):
        r = client.post(f"{P}/versions", json={})
    body = r.json()
    assert r.status_code == 500 and body["code"] == "internal_error" and body["request_id"] == r.headers["x-request-id"]
    assert "secret-internal-detail" not in r.text and "Traceback" not in r.text and "/srv/app" not in r.text
    assert any("secret-internal-detail" in (rec.exc_text or "") or rec.exc_info for rec in caplog.records)  # the detail went to the log
    assert client.get("/metrics").text.count("catalog_unhandled_errors_total 1") == 1
    assert client.get(f"{P}/components").status_code == 200  # the process keeps serving


def test_store_errors_map_to_documented_5xx_codes(tmp_path):
    client, _, hub = make_client(tmp_path)
    svc = hub.get("default")

    def raiser(exc):
        def f(*a, **k):
            raise exc
        return f

    svc.list_drafts = raiser(StoreCorruptedError("corrupt /secret/path"))  # a route that does not map store errors itself
    r = client.get(f"{P}/drafts")
    assert (r.status_code, r.json()["code"]) == (500, "store_corrupted") and "/secret/path" not in r.text
    svc.list_drafts = raiser(OSError(28, "No space left on device"))
    r = client.get(f"{P}/drafts")
    assert (r.status_code, r.json()["code"]) == (503, "store_unavailable") and "space" not in r.text
    svc.list_drafts = raiser(StoreError("cannot read"))
    assert client.get(f"{P}/drafts").json()["code"] == "store_unavailable"
    svc.__dict__.pop("list_drafts")
    assert client.get(f"{P}/drafts").status_code == 200


def test_handled_persistence_errors_keep_their_spr1_code(tmp_path, monkeypatch):
    client, *_ = make_client(tmp_path)
    monkeypatch.setattr("app.catalog.store.os.replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    r = client.post(f"{P}/components", json=card("P1"))
    assert r.status_code == 500 and r.json()["code"] == "persistence_error"


# ---- CORS ----------------------------------------------------------------------------------------------------------------
def test_cors_is_off_by_default_and_configurable(tmp_path):
    client, *_ = make_client(tmp_path)
    r = client.get(f"{P}/components", headers={"Origin": "https://ui.example"})
    assert "access-control-allow-origin" not in r.headers
    client2, *_ = make_client(tmp_path / "b", "all", cors_origins="https://ui.example, https://other.example")
    pre = client2.options(f"{P}/versions", headers={"Origin": "https://ui.example", "Access-Control-Request-Method": "POST",
                                                     "Access-Control-Request-Headers": "authorization,content-type"})
    assert pre.status_code == 200 and pre.headers["access-control-allow-origin"] == "https://ui.example"  # answered before authentication
    r = client2.get(f"{P}/components", headers={"Origin": "https://ui.example", **bearer("reader")})
    assert r.headers["access-control-allow-origin"] == "https://ui.example" and "ETag" in r.headers["access-control-expose-headers"]
    r = client2.get(f"{P}/components", headers={"Origin": "https://evil.example", **bearer("reader")})
    assert "access-control-allow-origin" not in r.headers
    r = client2.get(f"{P}/components", headers={"Origin": "https://ui.example"})
    assert r.status_code == 401 and r.headers["access-control-allow-origin"] == "https://ui.example"  # a browser can read the 401


# ---- OpenAPI and policy coverage -------------------------------------------------------------------------------------------
def test_every_route_of_the_app_is_in_the_operation_table(tmp_path):
    client, *_ = make_client(tmp_path)
    table = client.app.state.ops.table
    schema = client.app.openapi()
    checked = 0
    for path, methods in schema["paths"].items():
        for method in methods:
            assert table.find(method.upper(), path) is not None, f"{method.upper()} {path} has no access policy"
            checked += 1
    assert checked >= 30
    # and the table has no stale rows
    documented = {(m.upper(), p) for p, ms in schema["paths"].items() for m in ms}
    for op in table.operations:
        if op.group != "docs":
            assert (op.method, op.template) in documented, f"{op.method} {op.template} is not a route"


def test_openapi_documents_security_roles_errors_and_caching(tmp_path):
    client, *_ = make_client(tmp_path)
    schema = client.get("/openapi.json").json()
    assert set(schema["components"]["securitySchemes"]) == {"bearerAuth", "apiKeyAuth"}
    publish = schema["paths"][f"{P.replace('default', '{catalog}')}/versions"]["post"]
    assert publish["x-required-role"] == "publisher" and {"401", "403", "413", "429", "409"} <= set(publish["responses"])
    assert publish["security"] == [{"bearerAuth": []}, {"apiKeyAuth": []}] and "role `publisher`" in publish["description"]
    assert "audit_unavailable" in publish["responses"]["500"]["description"]
    snap = schema["paths"]["/api/v1/catalogs/{catalog}/versions/{version}/schema"]["get"]
    assert {"304", "401"} <= set(snap["responses"]) and {"ETag", "Cache-Control", "X-Request-ID"} <= set(snap["responses"]["200"]["headers"])
    assert "security" not in schema["paths"]["/health"]["get"] and "x-required-role" not in schema["paths"]["/ready"]["get"]
    assert schema["paths"]["/metrics"]["get"]["x-required-role"] == "admin" and schema["paths"]["/api/v1/audit"]["get"]["x-required-role"] == "admin"
    assert {"request_id", "required_role", "retry_after"} <= set(schema["components"]["schemas"]["ErrorResponse"]["properties"])
    assert client.app.openapi() is client.app.openapi()  # decorated once
