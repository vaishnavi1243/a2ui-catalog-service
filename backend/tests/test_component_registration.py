"""Persistent, API-managed custom components: register, persist, restart, delete, failure modes."""

import copy
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.catalog import store as store_module
from app.catalog.models import STATUS_CARD_EXAMPLE
from app.catalog.service import CatalogService, StoreConflictError
from app.catalog.store import FILENAME, StoreCorruptedError
from app.main import create_app

P = "/api/v1/catalog"


def card(name="StatusCard", **over):
    body = copy.deepcopy(STATUS_CARD_EXAMPLE)
    body["name"] = name
    for ex in body["examples"]:
        ex["component"]["component"] = name
    body.update(over)
    return body


@pytest.fixture()
def store_file(settings):
    return settings.data_dir / FILENAME


def restart(settings):
    """A fresh process-equivalent: new registry, new service, loaded from the same data directory."""
    service = CatalogService.default(settings)
    return service, TestClient(create_app(settings, service))


def stored_names(path):
    return [c["name"] for c in json.loads(path.read_text())["components"]]


# ---- 1-3. register, persist, immediately available ----------------------------------------------
def test_register_returns_201_and_the_component(client):
    r = client.post(f"{P}/components", json=card())
    assert r.status_code == 201
    assert r.headers["location"] == f"{P}/components/StatusCard"
    body = r.json()
    assert (body["name"], body["kind"], body["source"], body["version"]) == ("StatusCard", "custom", "api", "1.0.0")
    assert body["required_properties"] == ["status", "title"] and {"message", "onSelect", "weight"} <= set(body["optional_properties"])
    assert body["schema"]["properties"]["component"] == {"const": "StatusCard"}  # protocol parts added by the service


def test_registration_is_persisted_to_the_json_file(client, store_file):
    assert json.loads(store_file.read_text()) == {"format_version": 1, "components": []}  # created empty at startup
    client.post(f"{P}/components", json=card())
    doc = json.loads(store_file.read_text())
    assert doc["format_version"] == 2 and [c["name"] for c in doc["components"]] == ["StatusCard"]  # SPR 1: history is stored, so format 2
    saved = doc["components"][0]
    assert {"name", "description", "schema", "category", "tags", "examples", "version", "renderer"} <= set(saved)
    assert "kind" not in saved and "source" not in saved  # implied by the file


def test_available_immediately_everywhere(client):
    client.post(f"{P}/components", json=card())
    assert "StatusCard" in client.get(P).json()["components"]
    assert "StatusCard" in [c["name"] for c in client.get(f"{P}/components").json()["components"]]
    assert client.get(f"{P}/components", params={"source": "api"}).json()["total"] == 1
    assert client.get(f"{P}/components/StatusCard").json()["examples"]
    bundle = client.get(f"{P}/schema").json()
    assert "StatusCard" in bundle["catalog"]["components"]
    assert "StatusCard" in {r["$ref"].rsplit("/", 1)[1] for r in bundle["catalog"]["$defs"]["anyComponent"]["oneOf"]}
    assert "### StatusCard" in client.get(f"{P}/instructions").text
    ext = client.get(P).json()["x-catalogService"]
    assert ext["components"]["StatusCard"]["source"] == "api" and ext["counts"]["custom"] == 4
    ok = client.post(f"{P}/validate", json={"component": {"id": "s", "component": "StatusCard", "title": "T", "status": "ok"}}).json()
    bad = client.post(f"{P}/validate", json={"component": {"id": "s", "component": "StatusCard", "title": "T", "status": "fine"}}).json()
    assert ok["valid"] and not bad["valid"] and bad["errors"][0]["code"] == "invalid_enum_value"


def test_registered_action_property_gets_action_validation(client):
    client.post(f"{P}/components", json=card())
    res = client.post(f"{P}/validate", json={"component": {"id": "s", "component": "StatusCard", "title": "T", "status": "ok", "onSelect": {"event": {}}}}).json()
    assert [e["code"] for e in res["errors"]] == ["invalid_action"]


# ---- 4. restart ---------------------------------------------------------------------------------
def test_component_survives_restart(client, settings):
    client.post(f"{P}/components", json=card())
    client.post(f"{P}/components", json=card("Badge", examples=[], schema={"properties": {"text": {"$ref": "common_types.json#/$defs/DynamicString"}}, "required": ["text"]}))
    service2, client2 = restart(settings)
    assert {"StatusCard", "Badge"} <= set(service2.registry.names())
    d = client2.get(f"{P}/components/StatusCard").json()
    assert d["source"] == "api" and d["schema"]["properties"]["status"]["enum"] == ["ok", "warning", "error", "unknown"]
    assert "StatusCard" in client2.get(P).json()["components"]
    assert client2.post(f"{P}/validate", json={"component": {"id": "s", "component": "StatusCard", "title": "T", "status": "ok"}}).json()["valid"]
    assert client2.get(f"{P}/components", params={"source": "api"}).json()["total"] == 2


# ---- 5-6. delete --------------------------------------------------------------------------------
def test_delete_removes_everywhere_immediately(client, store_file):
    client.post(f"{P}/components", json=card())
    r = client.delete(f"{P}/components/StatusCard")
    assert r.status_code == 204 and r.content == b""
    assert client.get(f"{P}/components/StatusCard").status_code == 404
    assert "StatusCard" not in client.get(P).json()["components"]
    assert "StatusCard" not in client.get(f"{P}/schema").json()["catalog"]["components"]
    assert "### StatusCard" not in client.get(f"{P}/instructions").text
    assert "StatusCard" not in [c["name"] for c in client.get(f"{P}/components").json()["components"]]
    assert client.post(f"{P}/validate", json={"component": {"id": "s", "component": "StatusCard", "title": "T", "status": "ok"}}).json()["errors"][0]["code"] == "unknown_component"
    assert stored_names(store_file) == []


def test_deletion_persists_across_restart(client, settings):
    client.post(f"{P}/components", json=card())
    client.post(f"{P}/components", json=card("Other", examples=[]))
    client.delete(f"{P}/components/StatusCard")
    service2, client2 = restart(settings)
    assert "StatusCard" not in service2.registry.names() and "Other" in service2.registry.names()


def test_name_can_be_reused_after_deletion(client):
    client.post(f"{P}/components", json=card())
    client.delete(f"{P}/components/StatusCard")
    assert client.post(f"{P}/components", json=card()).status_code == 201


def test_get_detail_schema_round_trips_into_post(client):
    client.post(f"{P}/components", json=card())
    schema = client.get(f"{P}/components/StatusCard").json()["schema"]
    client.delete(f"{P}/components/StatusCard")
    assert client.post(f"{P}/components", json=card(schema=schema)).status_code == 201


# ---- 7-9. conflicts and protected components ------------------------------------------------------------
@pytest.mark.parametrize("name", ["StatusCard", "Text", "KpiCard"])  # api, standard, developer-defined
def test_duplicate_name_rejected_across_all_sources(client, service, store_file, name):
    client.post(f"{P}/components", json=card())
    before_rev, before_file = service.registry.revision, store_file.read_text()
    r = client.post(f"{P}/components", json=card(name, examples=[]))
    assert r.status_code == 409 and r.json()["code"] == "component_exists" and name in r.json()["detail"]
    assert service.registry.revision == before_rev and store_file.read_text() == before_file


def test_standard_component_cannot_be_deleted(client, service):
    r = client.delete(f"{P}/components/Text")
    assert r.status_code == 403 and r.json()["code"] == "component_read_only" and "standard" in r.json()["detail"]
    assert "Text" in service.registry.names()


def test_developer_defined_component_cannot_be_deleted(client, service, store_file):
    r = client.delete(f"{P}/components/KpiCard")
    assert r.status_code == 403 and r.json()["code"] == "component_read_only" and "developer" in r.json()["detail"]
    assert "KpiCard" in service.registry.names() and "KpiCard" not in store_file.read_text()


def test_delete_unknown_is_404(client):
    r = client.delete(f"{P}/components/Nope")
    assert r.status_code == 404 and r.json()["code"] == "component_not_found" and "KpiCard" in r.json()["available"]


def test_developer_and_standard_definitions_are_never_written_to_the_store(client, store_file):
    client.post(f"{P}/components", json=card())
    assert stored_names(store_file) == ["StatusCard"]


# ---- 10. invalid definitions --------------------------------------------------------------------------
def schema_with(**props_and_more):
    base = {"properties": {"title": {"$ref": "common_types.json#/$defs/DynamicString"}}, "required": ["title"]}
    base.update(props_and_more)
    return base


BAD = {
    "reserved property id": dict(schema={"properties": {"id": {"type": "string"}}}),
    "reserved property component": dict(schema={"properties": {"component": {"const": "Other"}}}),
    "@-prefixed property": dict(schema={"properties": {"@call": {"type": "string"}}}),
    "bad property name": dict(schema={"properties": {"not valid": {"type": "string"}}}),
    "unknown top-level key": dict(schema=schema_with(unevaluatedProperties=True)),
    "allOf at top": dict(schema=schema_with(allOf=[{"$ref": "common_types.json#/$defs/Checkable"}])),
    "missing properties": dict(schema={"required": []}),
    "required not declared": dict(schema=schema_with(required=["nope"])),
    "external $ref": dict(schema={"properties": {"x": {"$ref": "https://evil.example/x.json"}}}),
    "file $ref": dict(schema={"properties": {"x": {"$ref": "file:///etc/passwd"}}}),
    "unknown common ref": dict(schema={"properties": {"x": {"$ref": "common_types.json#/$defs/Nope"}}}),
    "$id inside property": dict(schema={"properties": {"x": {"type": "string", "$id": "https://evil.example/"}}}),
    "$defs inside property": dict(schema={"properties": {"x": {"$defs": {"a": {}}, "type": "string"}}}),
    "unsafe regex": dict(schema={"properties": {"x": {"type": "string", "pattern": "(a+)+$"}}}),
    "invalid JSON Schema": dict(schema={"properties": {"x": {"type": "banana"}}}),
    "reserved name": dict(name="Surface"),
    "invalid example": dict(examples=[{"title": "bad", "component": {"id": "e", "component": "StatusCard", "title": "T", "status": "fine"}}]),
    "example for another component": dict(examples=[{"title": "bad", "component": {"id": "e", "component": "Text", "text": "x"}}]),
    "example with bad id": dict(examples=[{"title": "bad", "component": {"id": "my-card", "component": "StatusCard", "title": "T", "status": "ok"}}]),
}


@pytest.mark.parametrize("label", list(BAD))
def test_invalid_definitions_rejected_and_nothing_changes(client, service, store_file, label):
    before_rev, before_file = service.registry.revision, store_file.read_text()
    r = client.post(f"{P}/components", json=card(**BAD[label]))
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["code"] == "invalid_component_definition" and isinstance(body["detail"], list) and body["detail"]
    assert service.registry.revision == before_rev and store_file.read_text() == before_file
    assert "StatusCard" not in service.registry.names()


def test_every_problem_is_listed(client):
    r = client.post(f"{P}/components", json=card(schema={"properties": {"id": {"type": "string"}, "x": {"$ref": "http://e/x"}}, "required": ["zzz"]}))
    assert len(r.json()["detail"]) >= 3


def test_too_deep_and_too_large_schemas_rejected(client):
    deep = {"type": "object"}
    for _ in range(30):
        deep = {"type": "object", "properties": {"a": deep}}
    assert client.post(f"{P}/components", json=card(schema={"properties": {"x": deep}})).status_code == 422
    big = {"properties": {f"p{i}": {"type": "string", "description": "x" * 200} for i in range(400)}}
    assert client.post(f"{P}/components", json=card(schema=big)).status_code == 422


@pytest.mark.parametrize("field,value", [
    ("name", "lowercase"), ("name", "Has-Dash"), ("name", ""), ("name", "A" * 80), ("version", "v1"), ("category", "Bad Category"),
    ("renderer", {"renderer_id": "javascript:alert(1)"}), ("renderer", {"renderer_id": "x", "frameworks": ["a b"]}),
    ("tags", ["x"] * 25), ("description", ""),
])
def test_malformed_request_fields_rejected(client, field, value):
    r = client.post(f"{P}/components", json=card(**{field: value}))
    assert r.status_code == 422 and r.json()["code"] == "invalid_request"


@pytest.mark.parametrize("extra", [{"kind": "standard"}, {"source": "developer"}, {"path": "/etc/passwd"}, {"file": "../x.json"}, {"data_dir": "/tmp"}])
def test_caller_cannot_inject_source_kind_or_paths(client, extra):
    r = client.post(f"{P}/components", json={**card(), **extra})
    assert r.status_code == 422 and r.json()["code"] == "invalid_request"


def test_renderer_metadata_is_data_only(client):
    r = client.post(f"{P}/components", json=card(renderer={"renderer_id": "custom.status-card", "frameworks": ["react"], "min_renderer_version": "2.1.0"}))
    assert r.status_code == 201 and r.json()["renderer"]["frameworks"] == ["react"]


# ---- 11. malformed persistence file ----------------------------------------------------------------------
@pytest.mark.parametrize("content", [
    "{not json", "", "[]", '{"format_version": 1}', '{"format_version": 2, "components": []}',
    '{"format_version": 1, "components": [5]}', '{"format_version": 1, "components": [{"name": "X"}]}',
    '{"format_version": 1, "components": [{"name": "lowercase", "description": "d", "schema": {}, "renderer": {"renderer_id": "r"}}]}',
])
def test_malformed_store_fails_startup_and_is_never_overwritten(settings, content):
    settings.data_dir.mkdir(parents=True)
    path = settings.data_dir / FILENAME
    path.write_text(content)
    with pytest.raises(StoreCorruptedError, match="corrupted"):
        CatalogService.default(settings)
    assert path.read_text() == content  # not reset, not rewritten


def test_corrupted_store_stops_the_app_at_startup(settings):
    settings.data_dir.mkdir(parents=True)
    (settings.data_dir / FILENAME).write_text("{oops")
    with pytest.raises(StoreCorruptedError):
        with TestClient(create_app(settings)):  # lifespan loads the store
            pass


def test_duplicate_names_inside_the_file_are_corruption(settings):
    settings.data_dir.mkdir(parents=True)
    c = TestClient(create_app(settings, CatalogService.default(settings)))
    c.post(f"{P}/components", json=card())
    path = settings.data_dir / FILENAME
    doc = json.loads(path.read_text())
    doc["components"].append(doc["components"][0])
    path.write_text(json.dumps(doc))
    with pytest.raises(StoreCorruptedError, match="more than once"):
        CatalogService.default(settings)


def test_stored_name_colliding_with_a_source_component_fails_startup_without_discarding(settings):
    c = TestClient(create_app(settings, CatalogService.default(settings)))
    c.post(f"{P}/components", json=card())
    path = settings.data_dir / FILENAME
    doc = json.loads(path.read_text())
    doc["components"][0]["name"] = "KpiCard"
    doc["components"][0]["schema"]["properties"]["component"]["const"] = "KpiCard"
    path.write_text(json.dumps(doc))
    before = path.read_text()
    with pytest.raises(StoreConflictError, match="KpiCard"):
        CatalogService.default(settings)
    assert path.read_text() == before


def test_missing_file_and_directory_are_created_empty(settings):
    assert not settings.data_dir.exists()
    service = CatalogService.default(settings)
    path = settings.data_dir / FILENAME
    assert json.loads(path.read_text()) == {"format_version": 1, "components": []}
    assert service.api_definitions() == []


def test_valid_but_empty_store_loads(settings):
    settings.data_dir.mkdir(parents=True)
    (settings.data_dir / FILENAME).write_text('{"format_version": 1, "components": []}')
    assert CatalogService.default(settings).api_definitions() == []


# ---- 12. failed writes ---------------------------------------------------------------------------------
def break_replace(monkeypatch):
    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(store_module.os, "replace", boom)


def test_failed_write_on_register_changes_nothing(client, service, store_file, monkeypatch):
    client.post(f"{P}/components", json=card("First", examples=[]))
    before_rev, before_file, before_doc = service.registry.revision, store_file.read_text(), service.document
    break_replace(monkeypatch)
    r = client.post(f"{P}/components", json=card())
    assert r.status_code == 500 and r.json()["code"] == "persistence_error"
    assert "StatusCard" not in service.registry.names() and service.registry.revision == before_rev
    assert store_file.read_text() == before_file and service.document is before_doc
    assert [p.name for p in store_file.parent.iterdir() if p.name != "audit.jsonl"] == [FILENAME]  # temp file cleaned up (SPR 2: the audit log lives beside the stores)


def test_failed_write_on_delete_changes_nothing(client, service, store_file, monkeypatch):
    client.post(f"{P}/components", json=card())
    before_rev, before_file = service.registry.revision, store_file.read_text()
    break_replace(monkeypatch)
    r = client.delete(f"{P}/components/StatusCard")
    assert r.status_code == 500 and r.json()["code"] == "persistence_error"
    assert "StatusCard" in service.registry.names() and service.registry.revision == before_rev and store_file.read_text() == before_file
    monkeypatch.undo()
    assert client.delete(f"{P}/components/StatusCard").status_code == 204  # recovers once the disk works


def test_serialisation_failure_never_touches_the_existing_file(settings, store_file):
    store = store_module.CustomComponentStore(settings.data_dir)
    store.save([])
    before = store_file.read_text()

    class Unserialisable:
        def model_dump(self, **_):
            return {"x": {1, 2}}  # sets are not JSON

    with pytest.raises(store_module.StoreWriteError):
        store.save([Unserialisable()])
    assert store_file.read_text() == before


def test_write_is_atomic_replace_not_in_place(settings, store_file, monkeypatch):
    seen = {}
    real = os.replace

    def spy(src, dst):
        seen["src_exists_before"], seen["dst"] = os.path.exists(src), str(dst)
        return real(src, dst)

    monkeypatch.setattr(store_module.os, "replace", spy)
    store_module.CustomComponentStore(settings.data_dir).save([])
    assert seen["src_exists_before"] and seen["dst"].endswith(FILENAME)


# ---- 13. concurrency -----------------------------------------------------------------------------------
def test_concurrent_registration_of_the_same_name_has_one_winner(client, service, store_file):
    n = 16
    barrier = threading.Barrier(n)

    def attempt(_):
        barrier.wait()
        return client.post(f"{P}/components", json=card()).status_code

    with ThreadPoolExecutor(n) as pool:
        codes = list(pool.map(attempt, range(n)))
    assert sorted(codes) == [201] + [409] * (n - 1)
    assert stored_names(store_file) == ["StatusCard"]
    assert [d.name for d in service.api_definitions()] == ["StatusCard"]


def test_concurrent_registration_of_different_names_all_persist(client, service, store_file, settings):
    names = [f"Widget{i}" for i in range(20)]
    with ThreadPoolExecutor(10) as pool:
        codes = list(pool.map(lambda n: client.post(f"{P}/components", json=card(n, examples=[])).status_code, names))
    assert set(codes) == {201}
    assert sorted(stored_names(store_file)) == sorted(names)
    assert service.registry.revision >= len(names)
    restarted, _ = restart(settings)
    assert set(names) <= set(restarted.registry.names())  # the file is intact and loadable


def test_concurrent_register_delete_and_reads_do_not_corrupt_anything(client, store_file, settings):
    errors = []

    def writer(i):
        name = f"Churn{i % 4}"
        for _ in range(5):
            client.post(f"{P}/components", json=card(name, examples=[]))
            client.delete(f"{P}/components/{name}")

    def reader(_):
        for _ in range(20):
            for path in (P, f"{P}/components", f"{P}/schema"):
                if client.get(path).status_code != 200:
                    errors.append(path)

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(writer, range(4)))
        list(pool.map(reader, range(4)))
    assert not errors
    json.loads(store_file.read_text())  # still valid JSON
    CatalogService.default(settings)     # and still loadable


# ---- 14. revision and cache refresh -------------------------------------------------------------------
def test_revision_and_caches_refresh_after_each_successful_change(client, service):
    r0, doc0, val0 = service.registry.revision, service.document, service.validator
    assert service.document is doc0  # cached while nothing changes
    client.post(f"{P}/components", json=card())
    assert service.registry.revision == r0 + 1
    doc1, val1 = service.document, service.validator
    assert doc1 is not doc0 and val1 is not val0 and "StatusCard" in doc1["components"]
    client.delete(f"{P}/components/StatusCard")
    assert service.registry.revision == r0 + 2
    assert service.document is not doc1 and "StatusCard" not in service.document["components"]


def test_failed_registration_does_not_bump_revision_or_rebuild_caches(client, service):
    doc = service.document
    rev = service.registry.revision
    client.post(f"{P}/components", json=card(schema={"properties": {"id": {"type": "string"}}}))
    client.post(f"{P}/components", json=card("Text"))
    assert service.registry.revision == rev and service.document is doc


# ---- OpenAPI -----------------------------------------------------------------------------------------
def test_openapi_documents_new_endpoints(client):
    spec = client.get("/openapi.json").json()
    post = spec["paths"]["/api/v1/catalog/components"]["post"]
    delete = spec["paths"]["/api/v1/catalog/components/{name}"]["delete"]
    assert {"201", "409", "422", "500"} <= set(post["responses"])
    assert {"204", "403", "404", "500"} <= set(delete["responses"])
    examples = post["requestBody"]["content"]["application/json"]["examples"]
    assert examples["status_card"]["value"]["name"] == "StatusCard" and "minimal" in examples
    assert post["responses"]["409"]["content"]["application/json"]["example"]["code"] == "component_exists"
    schema = spec["components"]["schemas"]["ComponentCreate"]
    assert {"name", "description", "schema", "renderer"} <= set(schema["required"])
    for field in ("name", "description", "category", "tags", "version", "schema", "examples", "renderer"):
        assert schema["properties"][field].get("description") or field in ("category", "tags"), field
    assert schema["properties"]["name"]["examples"] == ["StatusCard"]
    assert schema["examples"][0]["name"] == "StatusCard"
    assert "ComponentSource" in spec["components"]["schemas"]
