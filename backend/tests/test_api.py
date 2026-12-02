P = "/api/v1/catalog"


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_get_catalog(client):
    r = client.get(P)
    assert r.status_code == 200
    body = r.json()
    assert body["protocolVersion"] == "1.0" and "KpiCard" in body["components"] and body["catalogId"]


def test_list_components_and_filters(client):
    body = client.get(f"{P}/components").json()
    assert body["total"] == 21 == len(body["components"])
    assert {c["name"] for c in client.get(f"{P}/components", params={"kind": "custom"}).json()["components"]} == {"KpiCard", "RevenueChart", "DataTable"}
    assert client.get(f"{P}/components", params={"category": "layout"}).json()["total"] == 7
    assert client.get(f"{P}/components", params={"tag": "chart"}).json()["components"][0]["name"] == "RevenueChart"
    assert client.get(f"{P}/components", params={"q": "zzzz"}).json()["total"] == 0
    assert client.get(f"{P}/components", params={"kind": "bogus"}).status_code == 422


def test_component_detail(client):
    r = client.get(f"{P}/components/KpiCard")
    assert r.status_code == 200
    body = r.json()
    assert body["kind"] == "custom" and body["required_properties"] == ["label", "value"]
    assert body["schema"]["properties"]["component"] == {"const": "KpiCard"} and body["examples"]


def test_component_detail_404(client):
    r = client.get(f"{P}/components/Nope")
    assert r.status_code == 404 and "KpiCard" in r.json()["detail"]


def test_schema_bundle(client):
    body = client.get(f"{P}/schema").json()
    assert set(body) == {"protocolVersion", "catalog", "commonTypes", "agentToRenderer"}
    assert "DynamicString" in body["commonTypes"]["$defs"]


def test_instructions_plain_text(client):
    r = client.get(f"{P}/instructions")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert "### RevenueChart" in r.text and "formatString" in r.text


def test_validate_valid_and_invalid(client):
    ok = client.post(f"{P}/validate", json={"component": {"id": "k", "component": "KpiCard", "label": "a", "value": "b"}}).json()
    assert ok["valid"] and ok["errors"] == []
    bad = client.post(f"{P}/validate", json={"component": {"id": "k", "component": "Nope"}}).json()
    assert not bad["valid"] and bad["errors"][0]["code"] == "unknown_component"


def test_validate_payload(client):
    msg = {"version": "1.0", "updateComponents": {"surfaceId": "s", "components": [{"id": "root", "component": "KpiCard", "label": "a"}]}}
    body = client.post(f"{P}/validate", json={"payload": [msg]}).json()
    assert not body["valid"] and body["errors"][0]["code"] == "missing_required_property"


def test_validate_request_needs_exactly_one(client):
    assert client.post(f"{P}/validate", json={}).status_code == 422
    assert client.post(f"{P}/validate", json={"component": {}, "payload": {}}).status_code == 422
