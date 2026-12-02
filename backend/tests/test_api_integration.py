"""Consumer-style tests: only HTTP, as another application would use the service."""

import json

P = "/api/v1/catalog"


def test_consumer_flow_discover_fetch_build_validate(client):
    cat = client.get(P).json()
    # 1. discover
    listing = client.get(f"{P}/components", params={"kind": "custom"}).json()
    names = [c["name"] for c in listing["components"]]
    assert names == ["DataTable", "KpiCard", "RevenueChart"] and set(names) <= set(cat["components"])
    # 2. build a surface from each component's documented example and validate it over HTTP
    comps = [{"id": "root", "component": "Column", "children": []}]
    for n in names:
        ex = client.get(f"{P}/components/{n}").json()["examples"][0]["component"]
        comps.append(ex)
        comps[0]["children"].append(ex["id"])
    payload = [{"version": "1.0", "createSurface": {"surfaceId": "dash", "catalogId": cat["catalogId"]}},
               {"version": "1.0", "updateComponents": {"surfaceId": "dash", "components": comps}}]
    ok = client.post(f"{P}/validate", json={"payload": payload}).json()
    assert ok == {"valid": True, "errors": [], "checked_components": 4}
    # 3. break it and read the structured errors
    comps[0]["children"].append("missing")
    bad = client.post(f"{P}/validate", json={"payload": payload}).json()
    assert bad["valid"] is False
    err = bad["errors"][0]
    assert set(err) == {"code", "message", "path", "component_id", "surface_id", "reference"}
    assert (err["code"], err["component_id"], err["reference"], err["surface_id"]) == ("dangling_reference", "root", "missing", "dash")


def test_catalogId_from_api_is_accepted_by_validate(client):
    cid = client.get(P).json()["catalogId"]
    body = {"payload": {"version": "1.0", "createSurface": {"surfaceId": "s", "catalogId": cid}}}
    assert client.post(f"{P}/validate", json=body).json()["valid"] is True


def test_schema_bundle_is_self_consistent(client):
    bundle = client.get(f"{P}/schema").json()
    assert bundle["catalog"] == client.get(P).json()
    for name, schema in bundle["catalog"]["components"].items():
        for part in [schema, *schema.get("allOf", [])]:
            for prop in part.get("properties", {}).values():
                ref = prop.get("$ref", "")
                if ref.startswith("common_types.json#/$defs/"):
                    assert ref.rsplit("/", 1)[1] in bundle["commonTypes"]["$defs"], (name, ref)


def test_catalog_json_is_generated_from_registry_not_static(client, service):
    from tests.test_registry import make

    assert "Badge" not in client.get(P).json()["components"]
    service.registry.register(make())
    assert "Badge" in client.get(P).json()["components"]
    assert client.get(f"{P}/components/Badge").status_code == 200
    assert "### Badge" in client.get(f"{P}/instructions").text
    assert "Badge" in client.get(f"{P}/schema").json()["catalog"]["components"]
    ok = client.post(f"{P}/validate", json={"component": {"id": "b", "component": "Badge", "text": "x"}}).json()
    assert ok["valid"]


def test_instructions_content_type_and_charset(client):
    r = client.get(f"{P}/instructions")
    assert r.headers["content-type"].startswith("text/plain")


def test_content_type_json_for_json_endpoints(client):
    for path in (P, f"{P}/components", f"{P}/components/Text", f"{P}/schema", "/health"):
        assert client.get(path).headers["content-type"].startswith("application/json")


# ---- error contract ----------------------------------------------------------------------
def test_not_found_error_shape(client):
    r = client.get(f"{P}/components/KpiCrad")
    body = r.json()
    assert r.status_code == 404 and body["code"] == "component_not_found"
    assert "KpiCrad" in body["detail"] and "KpiCard" in body["available"]


def test_unknown_route_error_shape(client):
    r = client.get("/api/v1/nope")
    assert r.status_code == 404 and r.json()["code"] == "not_found"


def test_method_not_allowed_error_shape(client):
    r = client.post(P)
    assert r.status_code == 405 and r.json()["code"] == "method_not_allowed"


def test_invalid_request_error_shape(client):
    for r in (client.get(f"{P}/components", params={"kind": "bogus"}), client.post(f"{P}/validate", json={}),
              client.post(f"{P}/validate", data="not json", headers={"content-type": "application/json"})):
        assert r.status_code == 422 and r.json()["code"] == "invalid_request" and isinstance(r.json()["detail"], list)


def test_validation_failures_are_200_results_not_http_errors(client):
    r = client.post(f"{P}/validate", json={"component": {"id": "x", "component": "Nope"}})
    assert r.status_code == 200 and r.json()["valid"] is False


def test_validate_partial_flag_over_http(client):
    frag = {"version": "1.0", "updateComponents": {"surfaceId": "s", "components": [{"id": "a", "component": "Text", "text": "x"}]}}
    assert client.post(f"{P}/validate", json={"payload": frag}).json()["valid"] is False
    assert client.post(f"{P}/validate", json={"payload": frag, "partial": True}).json()["valid"] is True


# ---- OpenAPI ---------------------------------------------------------------------------
def test_openapi_documents_every_operation(client):
    spec = client.get("/openapi.json").json()
    assert spec["info"]["description"] and spec["info"]["title"] == "A2UI Catalog Service"
    paths = spec["paths"]
    for p in ("/api/v1/catalog", "/api/v1/catalog/components", "/api/v1/catalog/components/{name}",
              "/api/v1/catalog/schema", "/api/v1/catalog/instructions", "/api/v1/catalog/validate", "/health"):
        assert p in paths, p
    for path, ops in paths.items():
        for method, op in ops.items():
            assert op.get("summary") and op.get("tags") and any(c.startswith("2") for c in op["responses"]), (method, path)
            if path.startswith("/api"):
                assert op.get("description"), (method, path)


def test_openapi_documents_errors_and_examples(client):
    spec = client.get("/openapi.json").json()
    ops = spec["paths"]
    assert "404" in ops["/api/v1/catalog/components/{name}"]["get"]["responses"]
    assert "422" in ops["/api/v1/catalog/validate"]["post"]["responses"]
    body = ops["/api/v1/catalog/validate"]["post"]["requestBody"]["content"]["application/json"]
    assert {"valid_component", "invalid_component", "surface_payload", "fragment"} <= set(body["examples"])
    schemas = spec["components"]["schemas"]
    assert {"ErrorResponse", "ValidationResult", "ValidationIssue", "ValidateRequest", "ComponentDetail"} <= set(schemas)
    assert {"code", "message", "path", "component_id", "surface_id", "reference"} == set(schemas["ValidationIssue"]["properties"])
    json.dumps(spec)


def test_docs_pages_served(client):
    assert client.get("/docs").status_code == 200 and client.get("/redoc").status_code == 200
