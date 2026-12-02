"""Starts the real server (uvicorn subprocess) and talks to it over a socket, as an external client would."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def base_url(tmp_path_factory):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "CATALOG_DATA_DIR": str(tmp_path_factory.mktemp("live-data"))}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level", "warning"],
                            cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                if httpx.get(f"{url}/health", timeout=0.5).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        else:
            raise RuntimeError("server did not start: " + proc.stderr.read().decode())
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_all_six_endpoints_over_real_http(base_url):
    c = httpx.Client(base_url=base_url + "/api/v1/catalog")
    cat = httpx.get(base_url + "/api/v1/catalog").json()
    assert cat["protocolVersion"] == "1.0" and len(cat["components"]) == 21
    assert c.get("/components").json()["total"] == 21
    assert c.get("/components/DataTable").json()["name"] == "DataTable"
    assert "common_types" in " ".join(c.get("/schema").json()["commonTypes"]["$id"].split("/"))
    assert "### KpiCard" in c.get("/instructions").text
    r = c.post("/validate", json={"component": {"id": "k", "component": "KpiCard", "label": "a", "value": "b"}})
    assert r.json()["valid"] is True


def test_real_http_error_contract(base_url):
    r = httpx.get(base_url + "/api/v1/catalog/components/Nope")
    assert r.status_code == 404 and r.json()["code"] == "component_not_found"
