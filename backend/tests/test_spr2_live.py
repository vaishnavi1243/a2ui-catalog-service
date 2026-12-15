"""SPR 2 over a real socket (uvicorn subprocess): authentication, ETag, request ids, and the fail-closed startup."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from tests.spr2_support import KEY_JSON, KEYS

BACKEND = Path(__file__).resolve().parents[1]


def _env(data_dir, **extra):
    return {**os.environ, "CATALOG_DATA_DIR": str(data_dir), **extra}


def _start(env):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level", "warning"],
                            cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return proc, f"http://127.0.0.1:{port}"


@pytest.fixture(scope="module")
def secured(tmp_path_factory):
    env = _env(tmp_path_factory.mktemp("live-secured"), CATALOG_AUTH_MODE="writes", CATALOG_AUTH_KEYS=KEY_JSON)
    proc, url = _start(env)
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


def test_auth_etag_and_request_id_over_real_http(secured):
    r = httpx.post(f"{secured}/api/v1/catalogs/arka/versions", json={})
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Bearer") and r.headers["x-request-id"]
    r = httpx.post(f"{secured}/api/v1/catalogs/arka/versions", json={}, headers={"Authorization": f"Bearer {KEYS['publisher']}", "X-Request-ID": "live-req-0001"})
    assert r.status_code == 201 and r.headers["x-request-id"] == "live-req-0001"
    sha = r.json()["sha256"]
    got = httpx.get(f"{secured}/api/v1/catalogs/arka/versions/1.9.0/schema")
    assert got.status_code == 200 and got.headers["etag"] == f'"{sha}"' and got.headers["cache-control"].endswith("immutable")
    again = httpx.get(f"{secured}/api/v1/catalogs/arka/versions/1.9.0/schema", headers={"If-None-Match": f'"{sha}"'})
    assert again.status_code == 304 and again.content == b""
    assert httpx.get(f"{secured}/ready").status_code == 200
    assert httpx.get(f"{secured}/metrics").status_code == 401
    assert "catalog_catalogues 2" in httpx.get(f"{secured}/metrics", headers={"X-API-Key": KEYS["admin"]}).text


def test_service_refuses_to_start_with_auth_on_and_no_keys(tmp_path):
    proc = subprocess.run([sys.executable, "-c", "import app.main"], cwd=BACKEND, env=_env(tmp_path, CATALOG_AUTH_MODE="all"),
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode != 0 and "refusing to start" in proc.stderr


def test_service_refuses_to_start_with_a_bad_key_file(tmp_path):
    (tmp_path / "keys.json").write_text("{nope")
    proc = subprocess.run([sys.executable, "-c", "import app.main"], cwd=BACKEND,
                          env=_env(tmp_path, CATALOG_AUTH_MODE="writes", CATALOG_AUTH_KEYS_FILE=str(tmp_path / "keys.json")),
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode != 0 and "not valid JSON" in proc.stderr
