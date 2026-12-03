"""SPR 2: readiness and metrics."""

from __future__ import annotations

import os

import pytest

from app.main import create_app
from tests.spr2_support import KEYS, P, bearer, card, make_client, make_settings, parse_metrics
from fastapi.testclient import TestClient

needs_non_root = pytest.mark.skipif(os.geteuid() == 0, reason="permission checks do not apply to root")


# ---- readiness ----------------------------------------------------------------------------------------------
def test_ready_is_200_when_everything_is_in_order(tmp_path):
    client, *_ = make_client(tmp_path)
    r = client.get("/ready")
    assert r.status_code == 200 and r.json() == {"status": "ready", "reasons": [], "request_id": r.headers["x-request-id"]}
    assert client.get("/health").json() == {"status": "ok"}  # liveness unchanged


def test_ready_is_503_when_the_catalogues_are_not_loaded(tmp_path):
    client = TestClient(create_app(make_settings(tmp_path)))  # no hub, lifespan not started: nothing loaded
    r = client.get("/ready")
    body = r.json()
    assert r.status_code == 503 and body["status"] == "not_ready" and body["reasons"] == [{"check": "catalogues", "detail": "the catalogues are not loaded"}]
    assert body["request_id"] == r.headers["x-request-id"] and r.headers["cache-control"] == "no-store"
    assert client.get("/health").status_code == 200  # alive, but not ready


def test_ready_after_lifespan_startup_and_startup_still_refuses_a_corrupt_store(tmp_path):
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        assert client.get("/ready").status_code == 200
    (settings.data_dir / "custom_components.json").write_text("{broken")
    with pytest.raises(Exception, match="corrupted"):
        with TestClient(create_app(settings)):
            pass  # the SPR 1 rule holds: startup refuses


def test_ready_notices_a_store_corrupted_after_startup_and_recovers(tmp_path):
    client, settings, hub = make_client(tmp_path)
    client.post("/api/v1/catalogs/arka/versions", json={})
    assert client.get("/ready").status_code == 200
    components = settings.data_dir / "custom_components.arka.json"
    good = components.read_text()
    components.write_text("{truncated")
    r = client.get("/ready")
    assert r.status_code == 503 and r.json()["reasons"] == [{"check": "stores", "detail": "the component store of catalogue 'arka' is unreadable or corrupted"}]
    assert str(settings.data_dir) not in r.text  # no file system paths in an unauthenticated endpoint
    assert client.get("/ready").status_code == 503  # still corrupt: re-checked (not cached as good)
    components.write_text(good)
    assert client.get("/ready").status_code == 200
    versions = settings.data_dir / "catalog_versions.arka.json"
    versions.write_text(versions.read_text().replace("sha256", "shaXXX", 1))
    r = client.get("/ready")
    assert r.status_code == 503 and "version store of catalogue 'arka'" in r.json()["reasons"][0]["detail"]
    versions.write_text("not json at all")
    assert client.get("/ready").status_code == 503


def test_ready_reports_a_catalogue_that_cannot_build(tmp_path):
    client, _, hub = make_client(tmp_path)
    svc = hub.get("arka")
    svc._cache = None

    class Broken:
        def build(self):
            raise RuntimeError("cannot build")

    svc._builder = Broken()
    r = client.get("/ready")
    assert r.status_code == 503 and r.json()["reasons"][0] == {"check": "catalogues", "detail": "catalogue 'arka' cannot build its document"}


@needs_non_root
def test_ready_is_503_when_the_data_directory_is_not_writable(tmp_path):
    client, settings, _ = make_client(tmp_path)
    settings.data_dir.chmod(0o500)
    try:
        r = client.get("/ready")
        checks = {x["check"] for x in r.json()["reasons"]}
        assert r.status_code == 503 and {"data_dir", "audit"} <= checks
    finally:
        settings.data_dir.chmod(0o700)
    assert client.get("/ready").status_code == 200


@needs_non_root
def test_ready_is_503_when_only_the_audit_location_is_unwritable(tmp_path):
    audit_dir = tmp_path / "auditdir"
    audit_dir.mkdir()
    client, *_ = make_client(tmp_path, audit_file=audit_dir / "audit.jsonl")
    audit_dir.chmod(0o500)
    try:
        r = client.get("/ready")
        assert r.status_code == 503 and r.json()["reasons"] == [{"check": "audit", "detail": "the audit directory is not writable"}]
        # and a write is refused cleanly rather than half-done
        w = client.post(f"{P}/components", json=card("NoAudit"))
        assert w.status_code == 500 and w.json()["code"] == "audit_unavailable"
        assert "NoAudit" not in client.get(f"{P}/components").text
    finally:
        audit_dir.chmod(0o700)
    assert client.get("/ready").status_code == 200


def test_ready_reports_an_existing_unwritable_audit_file(tmp_path, monkeypatch):
    client, settings, _ = make_client(tmp_path)
    client.post(f"{P}/versions", json={})
    real = os.access
    monkeypatch.setattr(os, "access", lambda p, mode, *a, **k: False if str(p).endswith("audit.jsonl") else real(p, mode, *a, **k))
    r = client.get("/ready")
    assert r.status_code == 503 and r.json()["reasons"][0] == {"check": "audit", "detail": "the audit file is not writable"}


def test_ready_needs_no_key_in_any_mode(tmp_path):
    client, *_ = make_client(tmp_path, "all")
    assert client.get("/ready").status_code == 200 and client.get("/health").status_code == 200


# ---- metrics ----------------------------------------------------------------------------------------------------
def test_metrics_text_parses_and_counters_move(tmp_path):
    client, *_ = make_client(tmp_path)
    first = parse_metrics(client.get("/metrics").text)
    client.get(f"{P}/components")
    client.get(f"{P}/components")
    client.get(f"{P}/components/Nope")
    client.post(f"{P}/versions", json={"version": "1.0.0"})
    client.post(f"{P}/drafts", json=card("Mx"))
    client.post(f"{P}/drafts", json=card("Mx"))  # 409
    client.post(f"{P}/drafts/Mx/publish")
    m = parse_metrics(client.get("/metrics").text)
    route = '/api/v1/catalogs/{catalog}/components'
    assert m[f'catalog_http_requests_total{{method="GET",route="{route}",status="200"}}'] == 2
    assert m[f'catalog_http_requests_total{{method="GET",route="{route}/{{name}}",status="404"}}'] == 1
    assert m['catalog_http_requests_total{method="POST",route="/api/v1/catalogs/{catalog}/drafts",status="409"}'] == 1
    assert m['catalog_conflicts_total'] == 1
    assert m['catalog_publishes_total{kind="catalogue_version"}'] == 1 and m['catalog_publishes_total{kind="component"}'] == 1
    assert m['catalog_audit_writes_total{phase="pending"}'] == 4 and m['catalog_audit_writes_total{phase="final"}'] == 4
    assert m['catalog_catalogues'] == 2 and m['catalog_versions{catalog="default"}'] == 1 and m['catalog_versions{catalog="arka"}'] == 0
    assert m['catalog_components{catalog="arka"}'] == 13 and m['catalog_components{catalog="default"}'] == 22  # 21 + the published Mx
    assert m['catalog_ready'] == 1
    key = 'catalog_http_request_duration_seconds_count{method="GET",route="/api/v1/catalogs/{catalog}/components"}'
    assert m[key] == 2 and m['catalog_http_request_duration_seconds_sum{method="GET",route="/api/v1/catalogs/{catalog}/components"}'] > 0
    buckets = [v for k, v in m.items() if k.startswith('catalog_http_request_duration_seconds_bucket{method="GET",route="/api/v1/catalogs/{catalog}/components"')]
    assert buckets == sorted(buckets) and buckets[-1] == 2  # cumulative, +Inf == count
    assert parse_metrics(client.get("/metrics").text)['catalog_http_requests_total{method="GET",route="/metrics",status="200"}'] == 2
    assert first["catalog_catalogues"] == 2


def test_metrics_unmatched_paths_use_one_label_and_cardinality_is_bounded(tmp_path):
    client, *_ = make_client(tmp_path)
    for i in range(5):
        client.get(f"/random/path/{i}")
    text = client.get("/metrics").text
    assert text.count('route="unmatched"') >= 1 and "/random/path" not in text
    assert parse_metrics(text)['catalog_http_requests_total{method="GET",route="unmatched",status="404"}'] == 5


def test_metrics_auth_failures_by_reason(tmp_path):
    client, *_ = make_client(tmp_path, "writes")
    client.post(f"{P}/versions", json={})
    client.post(f"{P}/versions", json={}, headers={"X-API-Key": "wrong-wrong-wrong-wrong"})
    client.post(f"{P}/versions", json={}, headers=bearer("reader"))
    client.post(f"{P}/versions", json={}, headers=bearer("reader"))
    m = parse_metrics(client.get("/metrics", headers=bearer("admin")).text)
    assert m['catalog_auth_failures_total{reason="missing"}'] == 1 and m['catalog_auth_failures_total{reason="invalid"}'] == 1
    assert m['catalog_auth_failures_total{reason="forbidden"}'] == 2


def test_metrics_access_follows_auth_mode(tmp_path):
    client, *_ = make_client(tmp_path / "a", "disabled")
    assert client.get("/metrics").status_code == 200  # open: bind it internally (docs/operations.md)
    client, *_ = make_client(tmp_path / "b", "writes")
    assert client.get("/metrics").status_code == 401 and client.get("/metrics", headers=bearer("publisher")).status_code == 403
    r = client.get("/metrics", headers=bearer("admin"))
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain; version=0.0.4") and r.headers["cache-control"] == "no-store"
    assert all(k not in r.text for k in KEYS.values())


def test_metrics_labels_are_escaped(tmp_path):
    from app.ops.metrics import Metrics

    m = Metrics()
    m.inc("catalog_auth_failures_total", {"reason": 'a"b\\c\nd'})
    assert 'reason="a\\"b\\\\c\\nd"' in m.render()
    assert parse_metrics(m.render())
