"""SPR 1 must not change `POST /components` (create and publish in one step) or `DELETE /components/{name}`.
These pin the behaviour the existing clients rely on, on the legacy and the explicit paths, for several catalogues."""

import copy
import json

import pytest

from app.catalog import store as store_module
from app.catalog.models import STATUS_CARD_EXAMPLE
from tests.conftest import ACME_SLUG, restart3

PATHS = {"legacy": "/api/v1/catalog", "default": "/api/v1/catalogs/default", "arka": "/api/v1/catalogs/arka", ACME_SLUG: f"/api/v1/catalogs/{ACME_SLUG}"}


def card(name="StatusCard"):
    body = copy.deepcopy(STATUS_CARD_EXAMPLE)
    body["name"] = name
    for ex in body["examples"]:
        ex["component"]["component"] = name
    return body


@pytest.fixture(params=list(PATHS))
def p(request):
    return PATHS[request.param]


def test_post_components_creates_and_publishes_at_once(client3, p):
    r = client3.post(f"{p}/components", json=card())
    assert r.status_code == 201
    assert r.headers["location"] == f"{p}/components/StatusCard"
    body = r.json()
    assert (body["name"], body["kind"], body["source"], body["version"]) == ("StatusCard", "custom", "api", "1.0.0")
    assert body["required_properties"] == ["status", "title"]
    assert body["schema"]["properties"]["component"] == {"const": "StatusCard"}
    assert client3.get(f"{p}/components/StatusCard").json() == body


def test_it_is_available_immediately_everywhere(client3, p):
    client3.post(f"{p}/components", json=card())
    names = [c["name"] for c in client3.get(f"{p}/components").json()["components"]]
    assert "StatusCard" in names
    assert "StatusCard" in client3.get(p).json()["components"]
    assert "StatusCard" in client3.get(f"{p}/schema").json()["catalog"]["components"]
    assert "### StatusCard" in client3.get(f"{p}/instructions").text
    ok = {"component": {"id": "s", "component": "StatusCard", "title": "API", "status": "ok"}}
    bad = {"component": {"id": "s", "component": "StatusCard", "title": "API", "status": "fine"}}
    assert client3.post(f"{p}/validate", json=ok).json()["valid"] is True
    assert client3.post(f"{p}/validate", json=bad).json()["valid"] is False


def test_error_paths_keep_their_status_and_codes(client3, p, monkeypatch):
    assert client3.post(f"{p}/components", json=card()).status_code == 201
    dup = client3.post(f"{p}/components", json=card())
    assert dup.status_code == 409 and dup.json()["code"] == "component_exists"
    for builtin in ("Column", "Text"):  # in every catalogue, standard or developer-defined
        r = client3.post(f"{p}/components", json=card(builtin))
        assert r.status_code == 409 and r.json()["code"] == "component_exists"
    invalid = card("Broken") | {"schema": {"properties": {"id": {"type": "string"}}}}
    r = client3.post(f"{p}/components", json=invalid)
    assert r.status_code == 422 and r.json()["code"] == "invalid_component_definition" and isinstance(r.json()["detail"], list)
    assert client3.post(f"{p}/components", json={"name": "x"}).json()["code"] == "invalid_request"
    before = client3.get(p).json()

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(store_module.os, "replace", boom)
    r = client3.post(f"{p}/components", json=card("Another"))
    assert r.status_code == 500 and r.json()["code"] == "persistence_error"
    assert client3.get(p).json() == before
    monkeypatch.undo()
    assert client3.post(f"{p}/components", json=card("Another")).status_code == 201


def test_delete_behaviour(client3, p):
    client3.post(f"{p}/components", json=card())
    assert client3.delete(f"{p}/components/StatusCard").status_code == 204
    assert client3.delete(f"{p}/components/StatusCard").status_code == 404
    assert client3.get(f"{p}/components/StatusCard").json()["code"] == "component_not_found"
    assert "StatusCard" not in client3.get(p).json()["components"]
    assert client3.delete(f"{p}/components/Column").status_code == 403
    assert client3.delete(f"{p}/components/Column").json()["code"] == "component_read_only"
    assert client3.post(f"{p}/components", json=card()).status_code == 201  # same name and content may come back


def test_registration_persists_across_a_restart(settings, p):
    hub, client = restart3(settings)
    created = client.post(f"{p}/components", json=card()).json()
    hub2, client2 = restart3(settings)
    assert client2.get(f"{p}/components/StatusCard").json() == created
    assert client2.post(f"{p}/validate", json={"component": {"id": "s", "component": "StatusCard", "title": "t", "status": "ok"}}).json()["valid"]
    client2.delete(f"{p}/components/StatusCard")
    hub3, client3_ = restart3(settings)
    assert client3_.get(f"{p}/components/StatusCard").status_code == 404


def test_the_legacy_and_explicit_forms_address_the_same_default_store(client3):
    client3.post("/api/v1/catalog/components", json=card())
    assert client3.get("/api/v1/catalogs/default/components/StatusCard").status_code == 200
    assert client3.get("/api/v1/catalogs/arka/components/StatusCard").status_code == 404


def test_a_post_with_a_name_in_both_forms_serialises_to_the_documented_file(settings, client3):
    client3.post("/api/v1/catalog/components", json=card())
    doc = json.loads((settings.data_dir / "custom_components.json").read_text())
    assert [c["name"] for c in doc["components"]] == ["StatusCard"]
    assert "kind" not in doc["components"][0] and "source" not in doc["components"][0] and "deprecation" not in doc["components"][0]
