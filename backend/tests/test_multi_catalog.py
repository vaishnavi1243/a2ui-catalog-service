"""Catalog separation: explicit selection, legacy aliases, isolation, per-catalog persistence, generic catalog unchanged."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.catalog.hub import CatalogHub
from app.main import create_app

GOLDEN = json.loads((Path(__file__).parent / "golden" / "generic_catalog.json").read_text())
ARKA_ID = "urn:arka:catalog:analytics:1.3.0"
DEFAULT_ID = "https://a2ui-catalog-service.local/catalogs/default/v1_0/catalog.json"
BADGE = {"name": "Badge", "description": "A small label.",
         "schema": {"properties": {"text": {"$ref": "common_types.json#/$defs/DynamicString"}}, "required": ["text"]},
         "renderer": {"renderer_id": "custom.badge"}}
NEW_FIELDS = {"owner", "platform_owned", "property_meta"}


# ---- the catalogs ------------------------------------------------------------------------------
def test_catalog_list_names_every_catalog_with_its_own_id_and_version(hclient):
    items = {c["slug"]: c for c in hclient.get("/api/v1/catalogs").json()}
    assert set(items) == {"default", "arka"}
    assert items["default"]["catalog_id"] == DEFAULT_ID and items["default"]["version"] == "0.1.0"
    assert items["arka"]["catalog_id"] == ARKA_ID and items["arka"]["version"] == "1.3.0" and items["arka"]["owner"] == "arka"
    assert items["arka"]["component_count"] == 10 and items["default"]["component_count"] == 21
    assert items["arka"]["links"]["validate"] == "/api/v1/catalogs/arka/validate"


def test_hub_requires_distinct_catalog_ids(service):
    with pytest.raises(ValueError, match="own catalogId"):
        CatalogHub({"default": service, "twin": service})


# ---- the same name, different definitions --------------------------------------------------------
def test_same_component_name_has_different_definitions_in_each_catalog(hclient):
    generic = hclient.get("/api/v1/catalogs/default/components/KpiCard").json()
    arka = hclient.get("/api/v1/catalogs/arka/components/KpiCard").json()
    assert generic["required_properties"] == ["label", "value"]
    assert arka["required_properties"] == ["highlights", "subtitle", "title"]
    for name in ("KpiCard", "DataTable", "Column", "Text"):
        a = hclient.get(f"/api/v1/catalogs/default/components/{name}").json()["schema"]
        b = hclient.get(f"/api/v1/catalogs/arka/components/{name}").json()["schema"]
        assert a != b, name


def test_each_catalog_accepts_its_own_shape_and_refuses_the_others(hclient):
    generic = {"id": "k", "component": "KpiCard", "label": "Revenue", "value": "$1.2M"}
    arka = {"id": "k", "component": "KpiCard", "title": "T", "subtitle": "S", "highlights": []}

    def ok(catalog, comp):
        return hclient.post(f"/api/v1/catalogs/{catalog}/validate", json={"component": comp}).json()["valid"]

    assert ok("default", generic) and not ok("arka", generic)
    assert ok("arka", arka) and not ok("default", arka)


def test_a_catalog_does_not_see_the_other_catalogs_components(hclient):
    assert hclient.get("/api/v1/catalogs/default/components/Notice").status_code == 404
    assert hclient.get("/api/v1/catalogs/arka/components/Row").status_code == 404
    assert "BarChart" not in hclient.get("/api/v1/catalogs/default").json()["components"]
    assert "RevenueChart" not in hclient.get("/api/v1/catalogs/arka").json()["components"]


# ---- explicit selection on every operation -------------------------------------------------------
ENDPOINTS = [("get", "", None), ("get", "/components", None), ("get", "/components/Text", None), ("get", "/schema", None),
             ("get", "/instructions", None), ("post", "/validate", {"component": {"id": "t", "component": "Text", "text": "x"}})]


@pytest.mark.parametrize(("method", "suffix", "body"), ENDPOINTS)
@pytest.mark.parametrize("slug", ["default", "arka"])
def test_every_operation_names_its_catalog_in_headers(hclient, method, suffix, body, slug):
    r = hclient.request(method, f"/api/v1/catalogs/{slug}{suffix}", json=body)
    assert r.status_code == 200
    expected_id = ARKA_ID if slug == "arka" else DEFAULT_ID
    assert (r.headers["x-catalog-slug"], r.headers["x-catalog-id"]) == (slug, expected_id)
    assert r.headers["x-catalog-version"] == ("1.3.0" if slug == "arka" else "0.1.0")


@pytest.mark.parametrize(("method", "suffix", "body"), [*ENDPOINTS, ("post", "/components", BADGE), ("delete", "/components/Badge", None)])
def test_unknown_catalog_is_a_clear_404_on_every_operation(hclient, method, suffix, body):
    r = hclient.request(method, f"/api/v1/catalogs/nope{suffix}", json=body)
    assert r.status_code == 404
    assert r.json() == {"detail": "Unknown catalog 'nope'. Available: default, arka", "code": "catalog_not_found", "available": ["default", "arka"]}


def test_bodies_name_the_catalog_on_the_explicit_form(hclient):
    listed = hclient.get("/api/v1/catalogs/arka/components").json()["catalog"]
    validated = hclient.post("/api/v1/catalogs/arka/validate", json={"component": {"id": "t", "component": "Text", "text": "x"}}).json()["catalog"]
    assert listed == validated == {"slug": "arka", "catalog_id": ARKA_ID, "version": "1.3.0"}


# ---- legacy paths are the default catalog, unchanged ---------------------------------------------
def test_legacy_paths_are_aliases_of_the_default_catalog(hclient):
    for suffix in ("", "/schema", "/instructions"):
        legacy = hclient.get(f"/api/v1/catalog{suffix}")
        explicit = hclient.get(f"/api/v1/catalogs/default{suffix}")
        assert legacy.status_code == explicit.status_code == 200
        assert legacy.headers["x-catalog-slug"] == "default"
        assert legacy.text == explicit.text, suffix
    legacy = hclient.get("/api/v1/catalog/components/KpiCard").json()
    explicit = hclient.get("/api/v1/catalogs/default/components/KpiCard").json()
    assert {k: v for k, v in explicit.items() if k not in NEW_FIELDS} == legacy  # the explicit form adds application metadata


def test_legacy_bodies_have_no_new_fields(hclient):
    listing = hclient.get("/api/v1/catalog/components").json()
    assert set(listing) == {"total", "components"} and not NEW_FIELDS & set(listing["components"][0])
    assert not NEW_FIELDS & set(hclient.get("/api/v1/catalog/components/Text").json())
    result = hclient.post("/api/v1/catalog/validate", json={"component": {"id": "t", "component": "Text", "text": "x"}}).json()
    assert result == {"valid": True, "errors": [], "checked_components": 1}


def test_legacy_validation_matches_the_explicit_default(hclient):
    body = {"component": {"id": "kpi", "component": "KpiCard", "label": "R", "value": "1", "color": "red"}}
    old = hclient.post("/api/v1/catalog/validate", json=body).json()
    new = hclient.post("/api/v1/catalogs/default/validate", json=body).json()
    new.pop("catalog")
    assert old == new and old["errors"][0]["code"] == "unsupported_property"


# ---- generic catalog is unchanged ----------------------------------------------------------------
def test_generic_catalog_document_is_unchanged(hub):
    doc = copy.deepcopy(hub.get("default").document)
    assert doc["x-catalogService"].pop("catalog") == {"slug": "default", "owner": None}  # the only addition
    assert doc == GOLDEN["catalog_document"]


def test_generic_instructions_are_unchanged(hub):
    assert hub.get("default").instructions() == GOLDEN["instructions_endpoint_text"]


def test_generic_component_definitions_are_unchanged(hub):
    svc = hub.get("default")
    assert svc.registry.names() == list(GOLDEN["components"])
    for name, golden in GOLDEN["components"].items():
        now = svc.registry.get(name).model_dump(mode="json", by_alias=True)
        assert {k: now[k] for k in golden} == golden, name
        assert now["owner"] is None and now["platform_owned"] is False and now["property_meta"] == {}


def test_adding_the_arka_catalog_did_not_change_the_generic_one(service, hub):
    """The generic catalog built alone (as before catalogs existed) equals the one inside the hub."""
    assert service.document == hub.get("default").document


# ---- persistence is scoped to the selected catalog -----------------------------------------------
def test_registration_is_scoped_to_the_selected_catalog(hclient):
    assert hclient.post("/api/v1/catalogs/arka/components", json=BADGE).status_code == 201
    assert hclient.get("/api/v1/catalogs/arka/components/Badge").status_code == 200
    assert hclient.get("/api/v1/catalogs/default/components/Badge").status_code == 404
    assert "Badge" in hclient.get("/api/v1/catalogs/arka").json()["components"]
    assert "Badge" not in hclient.get("/api/v1/catalog").json()["components"]
    use = {"component": {"id": "b", "component": "Badge", "text": "hi"}}
    assert hclient.post("/api/v1/catalogs/arka/validate", json=use).json()["valid"]
    assert not hclient.post("/api/v1/catalogs/default/validate", json=use).json()["valid"]


def test_each_catalog_has_its_own_store_file(hclient, settings):
    hclient.post("/api/v1/catalogs/arka/components", json=BADGE)
    arka_file = settings.data_dir / "custom_components.arka.json"
    default_file = settings.data_dir / "custom_components.json"
    assert [c["name"] for c in json.loads(arka_file.read_text())["components"]] == ["Badge"]
    assert json.loads(default_file.read_text())["components"] == []


def test_the_same_name_can_be_registered_in_each_catalog(hclient):
    other = {**BADGE, "description": "A different badge.",
             "schema": {"properties": {"label": {"$ref": "common_types.json#/$defs/DynamicString"}}, "required": ["label"]}}
    assert hclient.post("/api/v1/catalogs/arka/components", json=BADGE).status_code == 201
    assert hclient.post("/api/v1/catalogs/default/components", json=other).status_code == 201
    assert hclient.post("/api/v1/catalog/components", json=other).status_code == 409  # legacy = default: already there
    assert hclient.get("/api/v1/catalogs/arka/components/Badge").json()["required_properties"] == ["text"]
    assert hclient.get("/api/v1/catalogs/default/components/Badge").json()["required_properties"] == ["label"]


def test_registered_components_survive_a_restart_in_the_right_catalog(settings, hclient):
    hclient.post("/api/v1/catalogs/arka/components", json=BADGE)
    hclient.post("/api/v1/catalog/components", json={**BADGE, "name": "Chip"})
    restarted = TestClient(create_app(settings, hub=CatalogHub.default_set(settings)))
    assert restarted.get("/api/v1/catalogs/arka/components/Badge").status_code == 200
    assert restarted.get("/api/v1/catalogs/arka/components/Chip").status_code == 404
    assert restarted.get("/api/v1/catalogs/default/components/Chip").status_code == 200
    assert restarted.get("/api/v1/catalogs/default/components/Badge").status_code == 404


def test_deleting_is_scoped_and_contract_components_are_protected(hclient):
    hclient.post("/api/v1/catalogs/arka/components", json=BADGE)
    hclient.post("/api/v1/catalogs/default/components", json=BADGE)
    assert hclient.delete("/api/v1/catalogs/arka/components/Badge").status_code == 204
    assert hclient.get("/api/v1/catalogs/default/components/Badge").status_code == 200  # untouched
    locked = hclient.delete("/api/v1/catalogs/arka/components/KpiCard")
    assert locked.status_code == 403 and locked.json()["code"] == "component_read_only"
    assert hclient.get("/api/v1/catalogs/arka/components/KpiCard").status_code == 200


def test_a_contract_component_name_cannot_be_registered_over_in_its_catalog(hclient):
    r = hclient.post("/api/v1/catalogs/arka/components", json={**BADGE, "name": "KpiCard"})
    assert r.status_code == 409 and r.json()["code"] == "component_exists"


def test_registration_in_one_catalog_does_not_change_the_other(hub, hclient):
    before = copy.deepcopy(hub.get("default").document)
    hclient.post("/api/v1/catalogs/arka/components", json=BADGE)
    assert hub.get("default").document == before


def test_registering_validates_examples_against_the_selected_catalog(hclient):
    example = {"title": "uses a generic Text prop", "component": {"id": "b", "component": "Badge", "text": "x", "color": "red"}}
    r = hclient.post("/api/v1/catalogs/arka/components", json={**BADGE, "examples": [example]})
    assert r.status_code == 422 and r.json()["code"] == "invalid_component_definition"
    assert hclient.get("/api/v1/catalogs/arka/components/Badge").status_code == 404  # nothing changed


# ---- OpenAPI -----------------------------------------------------------------------------------
def test_openapi_documents_both_forms_and_the_catalog_parameter(hclient):
    spec = hclient.get("/openapi.json").json()
    paths = spec["paths"]
    for suffix in ("", "/components", "/components/{name}", "/schema", "/instructions", "/validate"):
        assert f"/api/v1/catalogs/{{catalog}}{suffix}" in paths and f"/api/v1/catalog{suffix}" in paths, suffix
    assert "/api/v1/catalogs" in paths
    operation = paths["/api/v1/catalogs/{catalog}/validate"]["post"]
    param = next(p for p in operation["parameters"] if p["name"] == "catalog")
    assert param["in"] == "path" and param["required"] is True
    assert "catalog_not_found" in json.dumps(operation["responses"]["404"])
    assert "arka_surface" in json.dumps(operation["requestBody"])
    legacy = paths["/api/v1/catalog/validate"]["post"]
    assert "catalog" not in [p["name"] for p in legacy.get("parameters", [])]
    assert {t["name"] for t in spec["tags"]} >= {"catalogs", "catalog (legacy alias of `default`)"}
