"""SPR 2: the audit log."""

from __future__ import annotations

import json
import threading

import pytest

from app.ops.audit import AuditLog, AuditUnavailableError, outcome_of
from tests.spr2_support import KEYS, NAMES, P, audit_records, bearer, card, make_client


def finals(settings, **match):
    return [r for r in audit_records(settings) if r["outcome"] != "pending" and all(r.get(k) == v for k, v in match.items())]


def test_every_write_kind_is_recorded_with_pending_then_final(tmp_path):
    client, settings, _ = make_client(tmp_path, "writes")
    pub, auth = bearer("publisher"), bearer("author")
    steps = [
        ("draft.create", client.post(f"{P}/drafts", json=card("A1"), headers=auth), 201),
        ("draft.update", client.put(f"{P}/drafts/A1", json=card("A1"), headers=auth), 200),
        ("component.publish", client.post(f"{P}/drafts/A1/publish", headers=pub), 201),
        ("component.deprecate", client.post(f"{P}/components/A1/deprecate", json={"reason": "r"}, headers=pub), 200),
        ("component.register", client.post(f"{P}/components", json=card("B1"), headers=pub), 201),
        ("component.delete", client.delete(f"{P}/components/B1", headers=pub), 204),
        ("draft.create", client.post(f"{P}/drafts", json=card("C1"), headers=auth), 201),
        ("draft.delete", client.delete(f"{P}/drafts/C1", headers=auth), 204),
        ("version.publish", client.post(f"{P}/versions", json={"version": "3.0.0", "notes": "n"}, headers=pub), 201),
        ("version.deprecate", client.post(f"{P}/versions/3.0.0/deprecate", json={"reason": "r"}, headers=pub), 200),
    ]
    records = audit_records(settings)
    assert len(records) == 2 * len(steps)
    for (action, response, status), (pending, final) in zip(steps, zip(records[::2], records[1::2], strict=True), strict=True):
        assert response.status_code == status
        assert (pending["outcome"], pending["status"]) == ("pending", None)
        assert (final["outcome"], final["status"], final["action"]) == ("success", status, action)
        assert pending["request_id"] == final["request_id"] == response.headers["x-request-id"]
        assert final["catalog"] == "default" and final["method"] and final["path"].startswith("/api/v1/")
        assert final["actor"]["role"] in ("author", "publisher") and final["actor"]["name"].endswith("-user")
    by_action = {r["action"]: r for r in records if r["outcome"] == "success"}
    assert by_action["version.publish"]["target"] == {"name": None, "version": "3.0.0"}
    published = client.get(f"{P}/versions/3.0.0", headers=bearer("reader")).json()
    assert by_action["version.publish"]["content_sha256"] == published["sha256"]
    assert by_action["version.deprecate"]["content_sha256"] == published["sha256"]
    assert by_action["component.register"]["target"]["name"] == "B1" and by_action["component.register"]["request_sha256"]
    assert by_action["draft.update"]["target"]["name"] == "A1" and by_action["component.publish"]["target"]["version"] == "1.0.0"


def test_version_publish_without_version_takes_the_target_from_the_response(tmp_path):
    client, settings, _ = make_client(tmp_path)
    client.post("/api/v1/catalogs/arka/versions")
    final = finals(settings, action="version.publish")[0]
    assert final["catalog"] == "arka" and final["target"]["version"] == "1.3.0"
    assert final["content_sha256"] == "39577a0acfbfe4dcd6573460df76a8d4b470ad80f6193d2943ede819e4da8bc8"
    assert final["actor"] == {"name": "anonymous", "role": "anonymous"}  # auth disabled


def test_legacy_write_routes_record_the_default_catalog(tmp_path):
    client, settings, _ = make_client(tmp_path)
    client.post("/api/v1/catalog/components", json=card("Lg"))
    assert finals(settings, action="component.register")[0]["catalog"] == "default"


def test_denied_attempts_are_audited_once_with_401_or_403(tmp_path):
    client, settings, _ = make_client(tmp_path, "writes")
    client.post(f"{P}/versions", json={"version": "1.0.0"})
    client.post(f"{P}/versions", json={"version": "1.0.0"}, headers=bearer("reader"))
    client.post(f"{P}/versions", json={"version": "1.0.0"}, headers={"Authorization": "Bearer bad-bad-bad-bad-bad-bad"})
    records = audit_records(settings)
    assert [(r["outcome"], r["status"]) for r in records] == [("denied", 401), ("denied", 403), ("denied", 401)]
    assert [r["actor"]["name"] for r in records] == ["anonymous", NAMES["reader"], "anonymous"]
    assert client.get(f"{P}/versions").json()["versions"] == []  # nothing was published


def test_conflict_and_error_outcomes(tmp_path):
    client, settings, _ = make_client(tmp_path)
    client.post(f"{P}/drafts", json=card("Dup"))
    assert client.post(f"{P}/drafts", json=card("Dup")).status_code == 409
    assert client.delete(f"{P}/drafts/Ghost").status_code == 404
    assert client.post(f"{P}/drafts", json={"name": 5}).status_code == 422
    client.post(f"{P}/versions", json={"version": "1.0.0"})
    client.post(f"{P}/components", json=card("Later"))
    assert client.post(f"{P}/versions", json={"version": "1.0.0"}).status_code == 409
    outcomes = [(r["action"], r["outcome"], r["status"]) for r in audit_records(settings) if r["outcome"] != "pending"]
    assert ("draft.create", "conflict", 409) in outcomes and ("draft.delete", "error", 404) in outcomes
    assert ("draft.create", "error", 422) in outcomes and ("version.publish", "conflict", 409) in outcomes
    assert outcome_of(500) == "error" and outcome_of(429) == "denied" and outcome_of(413) == "denied" and outcome_of(204) == "success"


def test_reads_validate_and_unknown_catalogues_are_not_written_attempts(tmp_path):
    client, settings, _ = make_client(tmp_path)
    client.get(f"{P}/components")
    client.post(f"{P}/validate", json={"component": {"id": "k", "component": "Text", "text": "a"}})
    assert audit_records(settings) == []
    client.post("/api/v1/catalogs/nope/versions")
    assert finals(settings)[0]["status"] == 404 and finals(settings)[0]["catalog"] == "nope"


def test_request_id_is_accepted_when_well_formed_and_audited(tmp_path):
    client, settings, _ = make_client(tmp_path)
    r = client.post(f"{P}/versions", json={}, headers={"X-Request-ID": "trace-abc.123_x"})
    assert r.headers["x-request-id"] == "trace-abc.123_x"
    assert {x["request_id"] for x in audit_records(settings)} == {"trace-abc.123_x"}
    r = client.post(f"{P}/versions", json={}, headers={"X-Request-ID": "bad id with spaces\t"})
    assert r.headers["x-request-id"] != "bad id with spaces" and len(r.headers["x-request-id"]) == 32


# ---- GET /api/v1/audit ---------------------------------------------------------------------------------
def seed(client):
    pub, auth = bearer("publisher"), bearer("author")
    client.post(f"{P}/drafts", json=card("S1"), headers=auth)
    client.post(f"{P}/drafts", json=card("S1"), headers=auth)  # conflict
    client.post("/api/v1/catalogs/arka/versions", json={}, headers=pub)
    client.post(f"{P}/versions", json={}, headers=bearer("reader"))  # denied


def test_audit_endpoint_needs_admin_and_filters(tmp_path):
    client, settings, _ = make_client(tmp_path, "writes")
    seed(client)
    admin = bearer("admin")
    assert client.get("/api/v1/audit").status_code == 401
    assert client.get("/api/v1/audit", headers=bearer("publisher")).status_code == 403
    page = client.get("/api/v1/audit", headers=admin).json()
    assert len(page["records"]) == len(audit_records(settings)) and page["next_cursor"] is None and page["corrupt_lines"] == 0
    q = lambda **p: client.get("/api/v1/audit", params=p, headers=admin).json()["records"]  # noqa: E731
    assert {r["catalog"] for r in q(catalog="arka")} == {"arka"}
    assert {r["actor"]["name"] for r in q(actor=NAMES["author"])} == {NAMES["author"]}
    assert {r["outcome"] for r in q(outcome="denied")} == {"denied"} and len(q(outcome="conflict")) == 1
    assert {r["outcome"] for r in q(outcome="pending")} == {"pending"}
    assert {r["action"] for r in q(action="draft.create")} == {"draft.create"}
    assert len(q(since="2000-01-01T00:00:00Z")) == len(audit_records(settings)) and q(since="2999-01-01T00:00:00Z") == []
    assert q(catalog="arka", outcome="success")[0]["target"]["version"] == "1.3.0"
    assert client.get("/api/v1/audit", params={"since": "yesterday"}, headers=admin).status_code == 422
    assert client.get("/api/v1/audit", params={"outcome": "weird"}, headers=admin).status_code == 422
    assert client.get("/api/v1/audit", params={"limit": 0}, headers=admin).status_code == 422
    assert client.get("/api/v1/audit", params={"cursor": "abc"}, headers=admin).status_code == 422


def test_audit_paging_with_limit_and_cursor_visits_every_record_once(tmp_path):
    client, settings, _ = make_client(tmp_path)
    for i in range(7):
        client.post(f"{P}/drafts", json=card(f"Pg{i}"))
    expected = [r["request_id"] + r["outcome"] for r in audit_records(settings)]
    seen, cursor = [], None
    for _ in range(20):
        page = client.get("/api/v1/audit", params={"limit": 4, **({"cursor": cursor} if cursor else {})}).json()
        seen += [r["request_id"] + r["outcome"] for r in page["records"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == expected and len(expected) == 14


def test_corrupt_and_torn_lines_are_skipped_counted_and_never_repaired(tmp_path):
    client, settings, _ = make_client(tmp_path)
    client.post(f"{P}/versions", json={"version": "1.0.0"})
    path = settings.data_dir / "audit.jsonl"
    good = path.read_text()
    with open(path, "a") as fh:
        fh.write("this is not json\n[1,2]\n{\"half\": ")  # a torn final line without newline
    page = client.get("/api/v1/audit").json()
    assert len(page["records"]) == 2 and page["corrupt_lines"] == 3 and page["corrupt_line_numbers"] == [3, 4, 5]
    client.post(f"{P}/versions", json={"version": "1.0.1"})  # the next append starts on a fresh line
    lines = path.read_text().splitlines()
    assert lines[:2] == good.splitlines() and lines[2:4] == ["this is not json", "[1,2]"] and lines[4] == '{"half": '
    assert json.loads(lines[5])["outcome"] == "pending" and json.loads(lines[6])["outcome"] == "success"
    assert client.get("/api/v1/audit").json()["corrupt_lines"] == 3


def test_audit_read_is_503_when_the_file_cannot_be_read(tmp_path, monkeypatch):
    client, settings, _ = make_client(tmp_path)
    client.post(f"{P}/versions", json={})
    monkeypatch.setattr("builtins.open", lambda *a, **k: (_ for _ in ()).throw(PermissionError("denied")) if str(a[0]).endswith("audit.jsonl") else open_real(*a, **k))
    r = client.get("/api/v1/audit")
    assert r.status_code == 503 and r.json()["code"] == "audit_unavailable"


open_real = open


# ---- failure behaviour ---------------------------------------------------------------------------------
def test_pending_record_failure_refuses_the_write_before_anything_changes(tmp_path, monkeypatch):
    client, settings, hub = make_client(tmp_path)
    svc = hub.get("default")
    client.post(f"{P}/components", json=card("Keep"))
    store_before = svc.store.path.read_text()
    revision = svc.registry.revision

    def broken(self, record):
        raise AuditUnavailableError("audit log audit.jsonl is not writable: OSError")

    monkeypatch.setattr(AuditLog, "append", broken)
    for response in (client.post(f"{P}/components", json=card("Lost")), client.post(f"{P}/versions", json={}), client.delete(f"{P}/components/Keep")):
        body = response.json()
        assert response.status_code == 500 and body["code"] == "audit_unavailable" and body["request_id"] == response.headers["x-request-id"]
    assert svc.store.path.read_text() == store_before and svc.registry.revision == revision and "Keep" in svc.registry.names()
    assert svc.versions.records() == []
    assert client.get(f"{P}/components").status_code == 200  # reads are unaffected
    monkeypatch.undo()
    assert client.post(f"{P}/components", json=card("Lost")).status_code == 201  # recovers once the log works


def test_final_record_failure_keeps_the_committed_response_and_flags_it(tmp_path, monkeypatch):
    client, settings, hub = make_client(tmp_path)
    real = AuditLog.append
    calls = []

    def flaky(self, record):
        calls.append(record["outcome"])
        if record["outcome"] != "pending":
            raise AuditUnavailableError("final failed")
        real(self, record)

    monkeypatch.setattr(AuditLog, "append", flaky)
    r = client.post(f"{P}/versions", json={"version": "4.0.0"})
    assert r.status_code == 201 and r.headers["x-audit-incomplete"] == "true"  # committed, and the gap is signalled
    assert hub.get("default").versions.get("4.0.0")
    assert [x["outcome"] for x in audit_records(settings)] == ["pending"]  # the pending record is the trace
    metrics = client.get("/metrics").text
    assert 'catalog_audit_failures_total{phase="final"} 1' in metrics and 'catalog_audit_writes_total{phase="pending"} 1' in metrics
    assert "x-audit-incomplete" not in client.get(f"{P}/components").headers


def test_denied_attempt_still_denied_when_audit_is_down(tmp_path, monkeypatch):
    client, settings, _ = make_client(tmp_path, "writes")
    monkeypatch.setattr(AuditLog, "append", lambda self, record: (_ for _ in ()).throw(AuditUnavailableError("down")))
    assert client.post(f"{P}/versions", json={}).status_code == 401
    assert client.post(f"{P}/versions", json={}, headers=bearer("reader")).status_code == 403


# ---- concurrency -----------------------------------------------------------------------------------------
def test_concurrent_appends_never_interleave_or_lose_lines(tmp_path):
    log = AuditLog(tmp_path / "a" / "audit.jsonl")
    threads, per_thread = 16, 40
    pad = "x" * 3000  # large lines: a torn or interleaved write would break JSON

    def worker(n):
        for i in range(per_thread):
            log.append({"ts": "t", "request_id": f"{n}-{i}", "pad": pad})

    ts = [threading.Thread(target=worker, args=(n,)) for n in range(threads)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    lines = (tmp_path / "a" / "audit.jsonl").read_text().splitlines()
    assert len(lines) == threads * per_thread
    assert {json.loads(line)["request_id"] for line in lines} == {f"{n}-{i}" for n in range(threads) for i in range(per_thread)}


def test_concurrent_http_writes_each_get_pending_and_final(tmp_path):
    client, settings, _ = make_client(tmp_path)
    ids = []

    def worker(n):
        for i in range(5):
            r = client.post(f"{P}/drafts", json=card(f"Cc{n}x{i}".replace("_", "")))
            ids.append(r.headers["x-request-id"])
            assert r.status_code == 201

    ts = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    records = audit_records(settings)
    assert len(records) == 2 * 40 and len(set(ids)) == 40
    for rid in ids:
        assert sorted(r["outcome"] for r in records if r["request_id"] == rid) == ["pending", "success"]
    assert len(client.get(f"{P}/drafts").json()["drafts"]) == 40


def test_default_audit_file_is_under_the_data_dir_and_can_be_moved(tmp_path):
    client, settings, _ = make_client(tmp_path)
    client.post(f"{P}/versions", json={})
    assert (settings.data_dir / "audit.jsonl").is_file()
    moved = tmp_path / "elsewhere" / "log.jsonl"
    client2, settings2, _ = make_client(tmp_path / "second", audit_file=moved)
    client2.post(f"{P}/versions", json={})
    assert moved.is_file() and not (settings2.data_dir / "audit.jsonl").exists()
