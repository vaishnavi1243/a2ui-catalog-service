"""SPR 1: immutable catalogue versions, version-specific retrieval and validation, deprecation, persistence."""

import copy
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.catalog import store as store_module
from app.catalog.hashing import sha256_of
from app.catalog.models import STATUS_CARD_EXAMPLE
from app.catalog.semver import SemVer
from app.catalog.service import CatalogService
from app.catalog.store import StoreCorruptedError
from tests.conftest import ACME_ID, ACME_SLUG, build_hub3, restart3

SLUGS = ["default", "arka", ACME_SLUG]
BADGE = {
    "name": "Badge", "description": "A small status label.",
    "schema": {"properties": {"text": {"$ref": "common_types.json#/$defs/DynamicString"}}, "required": ["text"]},
    "renderer": {"renderer_id": "custom.badge"},
}
BADGE_USE = {"id": "b", "component": "Badge", "text": "new"}


def base(slug):
    return f"/api/v1/catalogs/{slug}"


@pytest.fixture(params=SLUGS)
def slug(request):
    return request.param


# ---- publish, idempotent republish, immutable conflict -----------------------------------------------
def test_publish_freezes_the_live_document_with_its_hash(client3, slug):
    live = client3.get(base(slug))
    r = client3.post(f"{base(slug)}/versions", json={"notes": "first"})
    assert r.status_code == 201
    body = r.json()
    assert body["version"] == live.json()["x-catalogService"]["catalogVersion"]  # default: the catalogue's own version
    assert body["status"] == "published" and body["notes"] == "first"
    assert body["document"] == live.json()  # frozen exactly as served
    assert body["sha256"] == sha256_of(live.json()) == live.headers["x-catalog-sha256"]
    assert re.fullmatch(r"[0-9a-f]{64}", body["sha256"]) and body["published_at"].endswith("Z")
    assert body["catalog_id"] == live.json()["catalogId"] and body["protocol_version"] == "1.0"
    assert (r.headers["x-catalog-id"], r.headers["x-catalog-version"], r.headers["x-catalog-sha256"]) == (
        body["catalog_id"], body["version"], body["sha256"])


def test_publish_with_an_explicit_version_changes_only_the_catalog_version(client3, slug):
    live = client3.get(base(slug)).json()
    body = client3.post(f"{base(slug)}/versions", json={"version": "7.8.9"}).json()
    expected = copy.deepcopy(live)
    expected["x-catalogService"]["catalogVersion"] = "7.8.9"
    assert body["document"] == expected and body["sha256"] == sha256_of(expected)
    assert body["catalog_id"] == live["catalogId"]  # the catalogId never changes
    assert client3.get(base(slug)).json() == live  # the live document is untouched


def test_publish_without_a_body_is_allowed(client3):
    assert client3.post(f"{base('default')}/versions").status_code == 201


def test_republishing_identical_content_is_idempotent(client3, slug):
    first = client3.post(f"{base(slug)}/versions", json={"version": "1.0.0", "notes": "n"})
    second = client3.post(f"{base(slug)}/versions", json={"version": "1.0.0", "notes": "ignored on a repeat"})
    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json() == first.json()  # same record, same published_at, original notes
    assert len(client3.get(f"{base(slug)}/versions").json()["versions"]) == 1


def test_a_changed_catalogue_cannot_overwrite_a_published_version(client3, slug):
    first = client3.post(f"{base(slug)}/versions", json={"version": "1.0.0"}).json()
    assert client3.post(f"{base(slug)}/components", json=BADGE).status_code == 201
    live_hash = sha256_of(client3.get(base(slug)).json())
    r = client3.post(f"{base(slug)}/versions", json={"version": "1.0.0"})
    assert r.status_code == 409
    body = r.json()
    assert body["code"] == "catalog_version_immutable"
    assert body["existing_sha256"] == first["sha256"] and body["offered_sha256"] != first["sha256"]
    assert first["sha256"] in body["detail"] and body["offered_sha256"] in body["detail"]
    assert client3.get(f"{base(slug)}/versions/1.0.0").json() == first  # the snapshot did not move
    # the live hash moved on, which is why 1.0.0 conflicted; a new version takes it
    assert client3.post(f"{base(slug)}/versions", json={"version": "1.1.0"}).json()["sha256"] != first["sha256"] and live_hash


@pytest.mark.parametrize("bad", ["1.0", "v1.0.0", "1.0.0.0", "01.0.0", "latest", "", "1.0.0-", "1.0.0+"])
def test_an_invalid_semver_is_422_and_nothing_is_stored(client3, bad):
    assert client3.post(f"{base('default')}/versions", json={"version": bad}).status_code == 422
    assert client3.get(f"{base('default')}/versions").json()["versions"] == []


def test_unknown_fields_and_long_notes_are_422(client3):
    assert client3.post(f"{base('default')}/versions", json={"sha256": "x"}).status_code == 422
    assert client3.post(f"{base('default')}/versions", json={"notes": "x" * 2001}).status_code == 422


def test_unknown_catalog_is_404(client3):
    assert client3.post("/api/v1/catalogs/nope/versions", json={}).json()["code"] == "catalog_not_found"


# ---- listing ----------------------------------------------------------------------------------------
def test_versions_are_listed_in_semver_order_with_latest(client3, slug):
    for v in ["1.10.0", "1.2.0", "1.2.0-rc.1", "1.9.0", "0.1.0", "1.2.0-alpha", "1.2.0-rc.10", "1.2.0-rc.2"]:
        assert client3.post(f"{base(slug)}/versions", json={"version": v}).status_code == 201
    body = client3.get(f"{base(slug)}/versions").json()
    assert [v["version"] for v in body["versions"]] == [
        "0.1.0", "1.2.0-alpha", "1.2.0-rc.1", "1.2.0-rc.2", "1.2.0-rc.10", "1.2.0", "1.9.0", "1.10.0"]
    assert body["latest"] == "1.10.0"
    live = client3.get(base(slug)).json()
    assert body["catalog"] == {"slug": slug, "catalog_id": live["catalogId"]}
    first = body["versions"][0]
    assert set(first) == {"version", "status", "sha256", "published_at", "protocol_version", "component_count", "notes"}
    assert first["component_count"] == len(live["components"]) and first["status"] == "published"


def test_an_empty_list(client3):
    assert client3.get(f"{base('default')}/versions").json() == {
        "catalog": {"slug": "default", "catalog_id": client3.get(base("default")).json()["catalogId"]}, "latest": None, "versions": []}


def test_semver_comparator():
    ordered = ["0.0.1", "0.1.0", "1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2", "1.0.0-beta.11",
               "1.0.0-rc.1", "1.0.0", "1.0.1", "1.2.0", "1.10.0", "2.0.0"]
    assert sorted(reversed(ordered), key=SemVer.parse) == ordered
    assert SemVer.parse("1.0.0+a") != SemVer.parse("1.0.0+b") and SemVer.parse("1.0.0+a") < SemVer.parse("1.0.0+b")
    for bad in ["1", "1.0", "01.0.0", "1.0.0-01.", "x.y.z", "1.0.0-", ""]:
        with pytest.raises(ValueError):
            SemVer.parse(bad)


# ---- version-specific retrieval, schema, instructions, components, validation -------------------------
@pytest.fixture()
def two_versions(client3, slug):
    """1.0.0 = the catalogue as it is; 1.1.0 = after registering Badge."""
    client3.post(f"{base(slug)}/versions", json={"version": "1.0.0"})
    client3.post(f"{base(slug)}/components", json=BADGE)
    client3.post(f"{base(slug)}/versions", json={"version": "1.1.0"})
    return client3, slug


def test_get_version_returns_record_and_identity_headers(two_versions):
    client, slug = two_versions
    r = client.get(f"{base(slug)}/versions/1.0.0")
    body = r.json()
    assert set(body) == {"version", "status", "sha256", "published_at", "protocol_version", "catalog_id", "notes", "deprecation", "document"}
    assert body["sha256"] == sha256_of(body["document"]) == r.headers["x-catalog-sha256"]
    assert r.headers["x-catalog-version"] == "1.0.0" and r.headers["x-catalog-id"] == body["catalog_id"]
    assert "Badge" not in body["document"]["components"]
    assert "Badge" in client.get(f"{base(slug)}/versions/1.1.0").json()["document"]["components"]
    r404 = client.get(f"{base(slug)}/versions/9.9.9")
    assert r404.status_code == 404 and r404.json()["code"] == "catalog_version_not_found" and r404.json()["available"] == ["1.0.0", "1.1.0"]


def test_version_components_come_from_the_snapshot(two_versions):
    client, slug = two_versions
    old = client.get(f"{base(slug)}/versions/1.0.0/components").json()
    new = client.get(f"{base(slug)}/versions/1.1.0/components").json()
    live = client.get(f"{base(slug)}/components").json()
    assert "Badge" not in [c["name"] for c in old["components"]]
    assert new["components"] == live["components"] and new["total"] == live["total"] == old["total"] + 1
    assert old["catalog"]["version"] == "1.0.0" and old["catalog"]["slug"] == slug
    assert client.get(f"{base(slug)}/versions/1.0.0/components/Badge").json()["code"] == "component_not_found"
    assert client.get(f"{base(slug)}/versions/1.1.0/components/Badge").json() == client.get(f"{base(slug)}/components/Badge").json()
    assert client.get(f"{base(slug)}/versions/1.1.0/components", params={"source": "api"}).json()["total"] == 1
    assert client.get(f"{base(slug)}/versions/1.1.0/components", params={"q": "status label"}).json()["total"] == 1


def test_version_schema_and_instructions_come_from_the_snapshot(two_versions):
    client, slug = two_versions
    old_doc = client.get(f"{base(slug)}/versions/1.0.0").json()["document"]
    schema = client.get(f"{base(slug)}/versions/1.0.0/schema").json()
    live_schema = client.get(f"{base(slug)}/schema").json()
    assert schema["catalog"] == old_doc and set(schema) == set(live_schema)
    assert schema["commonTypes"] == live_schema["commonTypes"] and schema["agentToRenderer"] == live_schema["agentToRenderer"]
    instr = client.get(f"{base(slug)}/versions/1.0.0/instructions")
    assert instr.headers["content-type"].startswith("text/plain")
    assert instr.text == old_doc["instructions"] and "Badge" not in instr.text
    assert "### Badge" in client.get(f"{base(slug)}/versions/1.1.0/instructions").text == client.get(f"{base(slug)}/instructions").text
    assert client.get(f"{base(slug)}/versions/9.9.9/schema").status_code == 404
    assert client.get(f"{base(slug)}/versions/9.9.9/instructions").status_code == 404


def test_version_validation_uses_the_snapshot(two_versions):
    client, slug = two_versions
    body = {"component": BADGE_USE}
    old = client.post(f"{base(slug)}/versions/1.0.0/validate", json=body).json()
    new = client.post(f"{base(slug)}/versions/1.1.0/validate", json=body).json()
    live = client.post(f"{base(slug)}/validate", json=body).json()
    assert old["valid"] is False and old["errors"]
    assert new["valid"] is True and live["valid"] is True
    assert old["catalog"] == {"slug": slug, "catalog_id": client.get(base(slug)).json()["catalogId"], "version": "1.0.0"}
    payload = {"payload": [{"version": "1.0", "createSurface": {"surfaceId": "s", "catalogId": client.get(base(slug)).json()["catalogId"]}},
                           {"version": "1.0", "updateComponents": {"surfaceId": "s", "components": [BADGE_USE | {"id": "root"}]}}]}
    assert client.post(f"{base(slug)}/versions/1.1.0/validate", json=payload).json()["valid"] is True
    assert client.post(f"{base(slug)}/versions/1.0.0/validate", json=payload).json()["valid"] is False
    assert client.post(f"{base(slug)}/versions/1.0.0/validate", json={}).status_code == 422
    assert client.post(f"{base(slug)}/versions/9.9.9/validate", json=body).status_code == 404


def test_the_snapshot_survives_deleting_the_component_it_froze(two_versions):
    client, slug = two_versions
    assert client.delete(f"{base(slug)}/components/Badge").status_code == 204
    assert client.get(f"{base(slug)}/components/Badge").status_code == 404
    assert client.get(f"{base(slug)}/versions/1.1.0/components/Badge").status_code == 200
    assert client.post(f"{base(slug)}/versions/1.1.0/validate", json={"component": BADGE_USE}).json()["valid"] is True
    assert client.post(f"{base(slug)}/validate", json={"component": BADGE_USE}).json()["valid"] is False


# ---- deprecation --------------------------------------------------------------------------------------
def test_deprecation_keeps_the_version_retrievable_valid_and_hash_stable(two_versions):
    client, slug = two_versions
    before = client.get(f"{base(slug)}/versions/1.1.0").json()
    r = client.post(f"{base(slug)}/versions/1.1.0/deprecate", json={"reason": "superseded"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "deprecated" and body["sha256"] == before["sha256"] and body["document"] == before["document"]
    assert body["deprecation"]["reason"] == "superseded" and body["deprecation"]["deprecated_at"].endswith("Z")
    after = client.get(f"{base(slug)}/versions/1.1.0")
    assert after.json() == body and sha256_of(after.json()["document"]) == before["sha256"]
    assert client.post(f"{base(slug)}/versions/1.1.0/validate", json={"component": BADGE_USE}).json()["valid"] is True
    assert client.get(f"{base(slug)}/versions/1.1.0/components/Badge").status_code == 200
    assert client.get(f"{base(slug)}/versions/1.1.0/schema").status_code == 200
    listing = client.get(f"{base(slug)}/versions").json()
    assert [(v["version"], v["status"]) for v in listing["versions"]] == [("1.0.0", "published"), ("1.1.0", "deprecated")]
    assert listing["latest"] == "1.0.0"  # latest = highest that is not deprecated
    assert client.get(f"{base(slug)}/versions").json()["versions"][1]["sha256"] == before["sha256"]


def test_deprecation_errors(two_versions):
    client, slug = two_versions
    assert client.post(f"{base(slug)}/versions/9.9.9/deprecate", json={"reason": "x"}).json()["code"] == "catalog_version_not_found"
    assert client.post(f"{base(slug)}/versions/1.0.0/deprecate", json={}).status_code == 422
    assert client.post(f"{base(slug)}/versions/1.0.0/deprecate", json={"reason": ""}).status_code == 422
    assert client.post(f"{base(slug)}/versions/1.0.0/deprecate", json={"reason": "x"}).status_code == 200
    again = client.post(f"{base(slug)}/versions/1.0.0/deprecate", json={"reason": "x"})
    assert again.status_code == 409 and again.json()["code"] == "catalog_version_already_deprecated"


def test_a_deprecated_version_cannot_be_republished_with_other_content(client3):
    p = base("default")
    client3.post(f"{p}/versions", json={"version": "1.0.0"})
    client3.post(f"{p}/versions/1.0.0/deprecate", json={"reason": "x"})
    client3.post(f"{p}/components", json=BADGE)
    assert client3.post(f"{p}/versions", json={"version": "1.0.0"}).status_code == 409


# ---- restart persistence, store file ----------------------------------------------------------------------
def test_versions_survive_a_restart_byte_for_byte(settings, slug):
    hub, client = restart3(settings)
    client.post(f"{base(slug)}/components", json=BADGE)
    a = client.post(f"{base(slug)}/versions", json={"version": "1.0.0", "notes": "n"}).json()
    client.post(f"{base(slug)}/versions", json={"version": "1.1.0"})
    client.post(f"{base(slug)}/versions/1.1.0/deprecate", json={"reason": "r"})
    hub2, client2 = restart3(settings)
    assert client2.get(f"{base(slug)}/versions/1.0.0").json() == a
    listing = client2.get(f"{base(slug)}/versions").json()
    assert [(v["version"], v["status"]) for v in listing["versions"]] == [("1.0.0", "published"), ("1.1.0", "deprecated")]
    assert client2.get(f"{base(slug)}/versions/1.1.0").json()["deprecation"]["reason"] == "r"
    assert client2.post(f"{base(slug)}/versions/1.0.0/validate", json={"component": BADGE_USE}).json()["valid"] is True
    assert client2.post(f"{base(slug)}/versions", json={"version": "1.0.0", "notes": "n"}).status_code == 200  # still idempotent
    assert client2.get(f"{base(slug)}/versions/1.0.0/components/Badge").status_code == 200


def test_each_catalogue_has_its_own_version_file(settings, client3):
    for s in SLUGS:
        client3.post(f"{base(s)}/versions", json={"version": "3.0.0"})
    for s in SLUGS:
        doc = json.loads((settings.data_dir / f"catalog_versions.{s}.json").read_text())
        assert doc["format_version"] == 1 and [v["version"] for v in doc["versions"]] == ["3.0.0"]
        assert doc["versions"][0]["catalog_id"] == client3.get(base(s)).json()["catalogId"]
    assert client3.get(f"{base(ACME_SLUG)}/versions/3.0.0").json()["catalog_id"] == ACME_ID
    assert not list(settings.data_dir.glob(".*.tmp"))  # no temporary files left behind


def test_a_missing_version_file_is_an_empty_store_created_by_the_first_publish(settings, client3):
    assert not (settings.data_dir / "catalog_versions.default.json").exists()
    client3.post(f"{base('default')}/versions", json={})
    assert (settings.data_dir / "catalog_versions.default.json").exists()


def published_file(settings, slug="default"):
    hub, client = restart3(settings)
    client.post(f"{base(slug)}/versions", json={"version": "1.0.0"})
    return settings.data_dir / f"catalog_versions.{slug}.json"


def test_a_corrupted_version_store_refuses_to_start_and_is_not_touched(settings):
    path = published_file(settings)
    good = json.loads(path.read_text())
    tampered = copy.deepcopy(good)
    tampered["versions"][0]["document"]["title"] = "edited by hand"
    wrong_version = copy.deepcopy(good)
    wrong_version["versions"][0]["version"] = "1.0.1"
    duplicate = copy.deepcopy(good)
    duplicate["versions"].append(copy.deepcopy(good["versions"][0]))
    bad_hash = copy.deepcopy(good)
    bad_hash["versions"][0]["sha256"] = "0" * 64
    contents = [
        "{not json", "", "[]", '{"format_version": 1}', '{"format_version": 2, "versions": []}', '{"format_version": 1, "versions": [5]}',
        '{"format_version": 1, "versions": [{"version": "1.0.0"}]}',
        json.dumps(tampered), json.dumps(wrong_version), json.dumps(duplicate), json.dumps(bad_hash),
    ]
    for text in contents:
        path.write_text(text)
        with pytest.raises(StoreCorruptedError, match="catalogue version store"):
            build_hub3(settings)
        assert path.read_text() == text  # never reset, never rewritten
    path.write_text(json.dumps(good))
    build_hub3(settings)  # the intact file loads


def test_a_corrupted_version_store_stops_the_app_at_startup(settings):
    from fastapi.testclient import TestClient

    from app.main import create_app

    published_file(settings).write_text("{broken")
    with pytest.raises(StoreCorruptedError):
        with TestClient(create_app(settings)):
            pass


def test_a_failed_write_changes_nothing_and_reports_500(settings, client3, monkeypatch):
    p = base("default")
    client3.post(f"{p}/versions", json={"version": "1.0.0"})
    path = settings.data_dir / "catalog_versions.default.json"
    before = path.read_text()

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(store_module.os, "replace", boom)
    r = client3.post(f"{p}/versions", json={"version": "1.1.0"})
    assert r.status_code == 500 and r.json()["code"] == "persistence_error"
    assert client3.post(f"{p}/versions/1.0.0/deprecate", json={"reason": "x"}).status_code == 500
    assert path.read_text() == before
    assert [v["version"] for v in client3.get(f"{p}/versions").json()["versions"]] == ["1.0.0"]
    assert client3.get(f"{p}/versions/1.0.0").json()["status"] == "published"
    monkeypatch.undo()
    assert client3.post(f"{p}/versions", json={"version": "1.1.0"}).status_code == 201


# ---- concurrency -----------------------------------------------------------------------------------------
def test_concurrent_publishes_of_one_version_create_exactly_one(settings, hub3, slug):
    service = hub3.get(slug)
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda _: service.publish_version("1.0.0", None), range(48)))
    assert sum(1 for _, created in results if created) == 1
    assert len({r.sha256 for r, _ in results}) == 1
    doc = json.loads((settings.data_dir / f"catalog_versions.{slug}.json").read_text())
    assert [v["version"] for v in doc["versions"]] == ["1.0.0"]


def test_concurrent_publishes_of_different_versions_all_survive(settings, hub3, slug):
    service = hub3.get(slug)
    wanted = [f"1.{i}.0" for i in range(30)]
    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(lambda v: service.publish_version(v, None), wanted))
    assert [r.version for r in service.versions.records()] == wanted
    _, client = restart3(settings)
    assert [v["version"] for v in client.get(f"{base(slug)}/versions").json()["versions"]] == wanted


def test_concurrent_publish_over_http(client3):
    p = base("default")

    def publish(_):
        return client3.post(f"{p}/versions", json={"version": "2.0.0"}).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = sorted(pool.map(publish, range(16)))
    assert codes == [200] * 15 + [201]


def test_publish_and_component_registration_race_never_corrupts_a_snapshot(settings, hub3):
    service = hub3.get("default")
    names = [f"Widget{chr(65 + i)}" for i in range(8)]

    def register(name):
        body = copy.deepcopy(BADGE) | {"name": name, "renderer": {"renderer_id": f"custom.{name.lower()}"}}
        from app.catalog.models import ComponentCreate
        service.register_api_component(ComponentCreate.model_validate(body))

    def publish(i):
        return service.publish_version(f"1.{i}.0", None)[0]

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(register, n) for n in names] + [pool.submit(publish, i) for i in range(8)]
        for f in futures:
            f.result()
    for record in service.versions.records():  # each snapshot is internally consistent: hash, components and definitions agree
        assert sha256_of(record.document) == record.sha256
        assert sorted(record.document["components"]) == sorted(d.name for d in record.definitions)
    hub2, _ = restart3(settings)  # and the file loads (all hashes verified at load)
    assert len(hub2.get("default").versions.records()) == 8


# ---- independence, legacy surface, OpenAPI ----------------------------------------------------------------
def test_versioning_code_has_no_catalogue_specific_literals():
    root = Path(__file__).resolve().parents[1] / "app"
    files = [root / "catalog" / n for n in ("hashing.py", "semver.py", "versions.py", "clock.py", "store.py", "service.py")]
    files += [root / "api" / "routes" / n for n in ("versions.py", "lifecycle.py")]
    for f in files:
        text = f.read_text()
        assert not re.search(r"urn:arka|['\"]arka['\"]|['\"]acme['\"]|catalogs/arka", text), f.name


def test_acme_is_served_with_its_own_identity(client3):
    assert client3.get(base(ACME_SLUG)).json()["catalogId"] == ACME_ID
    v = client3.post(f"{base(ACME_SLUG)}/versions", json={}).json()
    assert v["catalog_id"] == ACME_ID and v["version"] == "2.0.0"
    assert client3.get(f"{base('default')}/versions").json()["versions"] == []  # versions are per catalogue


def test_the_legacy_unscoped_router_has_no_versioning_routes(client3):
    for method, path in [("get", "/versions"), ("post", "/versions"), ("get", "/drafts"), ("post", "/drafts"),
                         ("get", "/components/Badge/history")]:
        assert getattr(client3, method)(f"/api/v1/catalog{path}").status_code in (404, 405)


NEW_OPERATIONS = [
    ("post", "/versions"), ("get", "/versions"), ("get", "/versions/{version}"), ("get", "/versions/{version}/components"),
    ("get", "/versions/{version}/components/{name}"), ("get", "/versions/{version}/schema"), ("get", "/versions/{version}/instructions"),
    ("post", "/versions/{version}/validate"), ("post", "/versions/{version}/deprecate"),
    ("post", "/drafts"), ("get", "/drafts"), ("get", "/drafts/{name}"), ("put", "/drafts/{name}"), ("delete", "/drafts/{name}"),
    ("post", "/drafts/{name}/publish"), ("post", "/components/{name}/deprecate"), ("get", "/components/{name}/history"),
    ("get", "/components/{name}/versions/{version}"),
]
NEW_ERROR_CODES = [
    "catalog_version_immutable", "catalog_version_not_found", "catalog_version_already_deprecated", "invalid_catalog_version",
    "draft_not_found", "draft_exists", "draft_name_mismatch", "component_version_immutable", "component_version_not_higher",
    "component_already_deprecated", "invalid_replacement", "component_version_not_found", "component_read_only", "persistence_error",
]


def test_openapi_documents_every_new_route_and_error_code(client3):
    spec = client3.get("/openapi.json").json()
    for method, path in NEW_OPERATIONS:
        op = spec["paths"][f"/api/v1/catalogs/{{catalog}}{path}"][method]
        assert op["summary"] and len(op["description"]) > 40 and op["responses"], (method, path)
        assert any(code.startswith("2") for code in op["responses"])
    text = json.dumps(spec)
    for code in NEW_ERROR_CODES:
        assert code in text, code
    assert "sha256" in text
    legacy = [p for p in spec["paths"] if p.startswith("/api/v1/catalog/")]
    assert not any("version" in p or "draft" in p or "history" in p for p in legacy)
