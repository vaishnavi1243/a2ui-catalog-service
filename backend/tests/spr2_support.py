"""Helpers shared by the SPR 2 tests: keys, app factories, audit/metrics readers."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.catalog.hub import CatalogHub
from app.core.config import Settings
from app.main import create_app

KEYS = {
    "reader": "reader-key-0123456789abcdef",
    "author": "author-key-0123456789abcdef",
    "publisher": "publisher-key-0123456789abcdef",
    "admin": "admin-key-0123456789abcdef",
}
NAMES = {role: f"{role}-user" for role in KEYS}
ROLES = list(KEYS)  # ascending
KEY_JSON = json.dumps({key: {"name": NAMES[role], "role": role} for role, key in KEYS.items()})
P = "/api/v1/catalogs/default"


def make_settings(tmp_path: Path, mode: str = "disabled", **extra) -> Settings:
    values = {"data_dir": tmp_path / "data"}
    if mode != "disabled":
        values.update(auth_mode=mode, auth_keys=KEY_JSON)
    values.update(extra)
    return Settings(**values)


def make_client(tmp_path: Path, mode: str = "disabled", **extra) -> tuple[TestClient, Settings, CatalogHub]:
    settings = make_settings(tmp_path, mode, **extra)
    hub = CatalogHub.default_set(settings)
    return TestClient(create_app(settings, hub=hub)), settings, hub


def bearer(role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {KEYS[role]}"}


def card(name: str = "StatusCard", version: str = "1.0.0") -> dict:
    return {
        "name": name, "description": "A status.", "version": version,
        "schema": {"properties": {"text": {"$ref": "common_types.json#/$defs/DynamicString"}}, "required": ["text"]},
        "renderer": {"renderer_id": "custom.status"},
    }


def audit_records(settings: Settings) -> list[dict]:
    path = settings.audit_file or settings.data_dir / "audit.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


_SAMPLE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{.*\})? (-?[0-9.eE+\-]+|NaN|\+Inf)$')


def parse_metrics(text: str) -> dict[str, float]:
    """Parse the exposition text strictly: every non-comment line must be `name{labels} value`. Keys are `name{labels}`."""
    out: dict[str, float] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            assert line.startswith(("# HELP ", "# TYPE ")), line
            continue
        match = _SAMPLE.match(line)
        assert match, f"unparseable metrics line: {line!r}"
        out[match.group(1) + (match.group(2) or "")] = float(match.group(3))
    return out
