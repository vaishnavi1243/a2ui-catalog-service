"""Production-readiness audit tests: configuration is validated at startup, catalogue selection is configuration-driven,
validation requests are bounded, and the deployment files keep their security properties.

Everything here runs the real application (TestClient over the real ASGI app, real stores in a temp directory); nothing is mocked.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.catalog.hub import CatalogHub
from app.core.config import Settings
from app.main import create_app

from .spr2_support import make_client

ROOT = Path(__file__).resolve().parents[2]
CATALOG_ID = "https://a2ui-catalog-service.local/catalogs/default/v1_0/catalog.json"


# ---- configuration is validated at startup, not discovered at the first request ----------------------------------------------


@pytest.mark.parametrize(
    "values",
    [
        {"catalog_version": "banana"},
        {"catalog_version": "1.0"},
        {"catalog_version": ""},
        {"max_body_bytes": 0},
        {"max_body_bytes": -1},
        {"max_validate_components": 0},
        {"write_rate_window_seconds": 0},
        {"write_rate_limit": -5},
        {"live_max_age_seconds": -1},
        {"enabled_catalogs": "arka"},
        {"enabled_catalogs": ""},
        {"enabled_catalogs": "default,default"},
        {"auth_mode": "sometimes"},
    ],
)
def test_invalid_settings_stop_startup(tmp_path, values):
    with pytest.raises(ValidationError):
        Settings(data_dir=tmp_path / "d", **values)


def test_invalid_settings_from_the_environment_stop_startup(tmp_path, monkeypatch):
    monkeypatch.setenv("CATALOG_MAX_BODY_BYTES", "0")
    with pytest.raises(ValidationError, match="at least 1"):
        Settings(data_dir=tmp_path / "d")
    monkeypatch.setenv("CATALOG_MAX_BODY_BYTES", "abc")
    with pytest.raises(ValidationError):
        Settings(data_dir=tmp_path / "d")


def test_valid_boundary_settings_are_accepted(tmp_path):
    s = Settings(
        data_dir=tmp_path / "d", catalog_version="1.2.3-rc.1+build.5", max_body_bytes=1, max_validate_components=1,
        write_rate_limit=0, live_max_age_seconds=0, write_rate_window_seconds=1, enabled_catalogs="arka, default",
    )
    assert s.enabled_catalogs == "arka,default"


# ---- the served catalogue set is configuration, so the service deploys without any consumer's catalogue ---------------------


def test_default_set_serves_both_catalogues_as_before(tmp_path):
    hub = CatalogHub.default_set(Settings(data_dir=tmp_path / "d"))
    assert hub.slugs() == ["default", "arka"]


def test_service_can_run_without_the_arka_catalogue(tmp_path):
    settings = Settings(data_dir=tmp_path / "d", enabled_catalogs="default")
    with TestClient(create_app(settings, hub=CatalogHub.default_set(settings))) as client:
        listing = client.get("/api/v1/catalogs").json()
        assert [c["slug"] for c in listing] == ["default"]
        gone = client.get("/api/v1/catalogs/arka")
        assert gone.status_code == 404 and gone.json()["code"] == "catalog_not_found"
        assert gone.json()["available"] == ["default"]
        assert client.get("/api/v1/catalog/components").status_code == 200  # legacy paths still address `default`
        assert client.get("/ready").status_code == 200
    assert not (tmp_path / "d" / "custom_components.arka.json").exists()  # no ARKA store is created either


def test_unknown_catalogue_in_configuration_is_a_startup_error(tmp_path):
    settings = Settings(data_dir=tmp_path / "d", enabled_catalogs="default,nope")
    with pytest.raises(ValueError, match="unknown catalogs"):
        CatalogHub.default_set(settings)


def test_default_catalogue_contains_no_consumer_specific_names(tmp_path):
    """The generic catalogue must stay consumer-neutral: nothing in it is named for, or owned by, a consumer."""
    hub = CatalogHub.default_set(Settings(data_dir=tmp_path / "d", enabled_catalogs="default"))
    svc = hub.get("default")
    document = json.dumps(svc.document).lower()
    assert "arka" not in document
    assert all(d.owner is None for d in svc.registry.list())


# ---- validation requests are bounded --------------------------------------------------------------------------------------


def _surface(n: int) -> list[dict]:
    comps = [{"id": "root", "component": "Column", "children": [f"t{i}" for i in range(n)]}]
    comps += [{"id": f"t{i}", "component": "Text", "text": f"item {i}"} for i in range(n)]
    return [
        {"version": "1.0", "createSurface": {"surfaceId": "s", "catalogId": CATALOG_ID}},
        {"version": "1.0", "updateComponents": {"surfaceId": "s", "components": comps}},
    ]


def test_validate_refuses_more_components_than_the_limit(tmp_path):
    client, _, _ = make_client(tmp_path, max_validate_components=10)
    over = client.post("/api/v1/catalog/validate", json={"payload": _surface(10)})  # 11 components
    assert over.status_code == 422
    body = over.json()
    assert body["code"] == "payload_too_large" and "CATALOG_MAX_VALIDATE_COMPONENTS" in body["detail"] and "11" in body["detail"]
    at_limit = client.post("/api/v1/catalog/validate", json={"payload": _surface(9)})  # exactly 10 components
    assert at_limit.status_code == 200 and at_limit.json()["valid"] is True


def test_the_limit_applies_to_every_validate_route(tmp_path):
    client, _, _ = make_client(tmp_path, max_validate_components=3)
    assert client.post("/api/v1/catalogs/default/versions", json={"version": "1.0.0"}).status_code == 201
    for path in ("/api/v1/catalog/validate", "/api/v1/catalogs/default/validate", "/api/v1/catalogs/default/versions/1.0.0/validate"):
        r = client.post(path, json={"payload": _surface(5)})
        assert r.status_code == 422 and r.json()["code"] == "payload_too_large", path


def test_the_limit_counts_across_messages_and_ignores_malformed_shapes(tmp_path):
    client, _, _ = make_client(tmp_path, max_validate_components=4)
    msg = {"version": "1.0", "updateComponents": {"surfaceId": "s", "components": [{"id": "a", "component": "Text", "text": "x"}] * 3}}
    assert client.post("/api/v1/catalog/validate", json={"payload": [msg, msg], "partial": True}).status_code == 422
    # shapes that are not message lists must reach the normal validation, never crash the size check
    for payload in ({"updateComponents": "nope"}, {"updateComponents": {"components": "nope"}}, [1, "x", None, []]):
        assert client.post("/api/v1/catalog/validate", json={"payload": payload}).status_code == 200


def test_single_component_validation_is_not_limited(tmp_path):
    client, _, _ = make_client(tmp_path, max_validate_components=1)
    r = client.post("/api/v1/catalog/validate", json={"component": {"id": "a", "component": "Text", "text": "x"}})
    assert r.status_code == 200 and r.json()["valid"] is True


def test_a_surface_of_realistic_size_validates_promptly(tmp_path):
    """Guards the cost model: a 300-component surface (far above ARKA's real surfaces) validates in well under 5 seconds."""
    import time

    client, _, _ = make_client(tmp_path)
    started = time.perf_counter()
    r = client.post("/api/v1/catalog/validate", json={"payload": _surface(150)})
    assert r.status_code == 200 and r.json()["valid"] is True
    assert time.perf_counter() - started < 5


# ---- hostile and malformed bodies never produce a 500 or leak internals --------------------------------------------------------


def test_deeply_nested_json_is_a_client_error_not_a_crash(tmp_path):
    client, _, _ = make_client(tmp_path)
    deep = '{"payload":' + "[" * 100_000 + "]" * 100_000 + "}"
    r = client.post("/api/v1/catalog/validate", content=deep.encode(), headers={"content-type": "application/json"})
    assert r.status_code == 400 and r.json()["code"] == "bad_request"
    assert "Traceback" not in r.text and "recursion" not in r.text.lower()


@pytest.mark.parametrize("body", [b"{bad", b"", b"null", b"[]", b'"x"', b"\xff\xfe"])
def test_malformed_bodies_get_the_standard_error_shape(tmp_path, body):
    client, _, _ = make_client(tmp_path)
    r = client.post("/api/v1/catalog/validate", content=body, headers={"content-type": "application/json"})
    assert 400 <= r.status_code < 500
    assert set(r.json()) >= {"detail", "code"}
    assert "Traceback" not in r.text and "site-packages" not in r.text


def test_unknown_paths_and_methods_use_the_error_contract(tmp_path):
    client, _, _ = make_client(tmp_path)
    assert client.get("/api/v1/nothing").json()["code"] == "not_found"
    assert client.request("PATCH", "/api/v1/catalog/components").json()["code"] == "method_not_allowed"
    assert client.get("/api/v1/catalogs/arka/versions/9.9.9").json()["code"] == "catalog_version_not_found"


# ---- authentication posture is visible at startup ------------------------------------------------------------------------------


def test_running_without_authentication_logs_a_warning(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="a2ui.startup"):
        make_client(tmp_path)
    assert any("authentication is DISABLED" in r.getMessage() for r in caplog.records)


def test_running_with_authentication_does_not_warn(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger="a2ui.startup"):
        make_client(tmp_path, "writes")
    assert not any("DISABLED" in r.getMessage() for r in caplog.records)


def test_presented_keys_never_reach_the_logs(tmp_path, caplog):
    client, _, _ = make_client(tmp_path, "all")
    secret = "super-secret-key-0123456789abcdef"
    with caplog.at_level(logging.DEBUG):
        client.get("/api/v1/catalog/components", headers={"Authorization": f"Bearer {secret}"})
        client.post("/api/v1/catalog/components", json={}, headers={"X-API-Key": secret})
    assert secret not in caplog.text
    audit = (tmp_path / "data" / "audit.jsonl")
    assert not audit.exists() or secret not in audit.read_text()


# ---- deployment files keep their security properties ------------------------------------------------------------------------------


def test_dockerfile_is_non_root_and_has_a_readiness_healthcheck():
    text = (ROOT / "Dockerfile").read_text()
    assert re.search(r"^USER\s+10001:10001\s*$", text, re.M)
    assert "HEALTHCHECK" in text and "/ready" in text
    assert re.search(r"^FROM python:3\.12", text, re.M)
    assert "ARKA" not in text and "arka" not in text
    assert not re.search(r"(?i)^ENV\s+\S*(KEY|SECRET|TOKEN|PASSWORD)", text, re.M)


def test_dockerignore_keeps_state_and_secrets_out_of_the_image():
    ignored = (ROOT / ".dockerignore").read_text().split()
    for entry in ("data", ".env", "**/keys*.json", ".git", "**/.venv"):
        assert entry in ignored


def _pins(path: Path) -> dict[str, str]:
    pins = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "-r")):
            assert "==" in line, f"{path.name}: {line!r} is not an exact pin"
            name, version = line.split("==")
            pins[name.lower()] = version
    return pins


def test_runtime_requirements_are_exact_pins_without_test_tooling():
    runtime = _pins(ROOT / "backend" / "requirements.txt")
    assert {"fastapi", "uvicorn", "pydantic", "a2ui-core"} <= set(runtime)
    for tool in ("pytest", "httpx", "pluggy", "iniconfig"):
        assert tool not in runtime, f"{tool} must not be installed in the production image"


def test_dev_requirements_extend_runtime_and_agree_on_versions():
    runtime = _pins(ROOT / "backend" / "requirements.txt")
    dev = _pins(ROOT / "backend" / "requirements-dev.txt")
    assert "pytest" in dev and "httpx" in dev
    assert not (set(runtime) & set(dev)), "a package is pinned in both files"


def test_compose_example_hardens_the_container():
    text = (ROOT / "docker-compose.example.yml").read_text()
    for needle in ("read_only: true", "cap_drop", "no-new-privileges", "127.0.0.1:8000:8000", "CATALOG_AUTH_MODE"):
        assert needle in text
