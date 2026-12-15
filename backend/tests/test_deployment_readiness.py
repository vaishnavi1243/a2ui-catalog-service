"""Deployment readiness: restoring published versions into a fresh environment, and the deployment files."""

import json
import shutil
from pathlib import Path

import pytest

from app.catalog.versions import CatalogVersionStore
from app.ops.restore import RestoreRefused, main, restore_versions
from tests.spr2_support import make_client

ROOT = Path(__file__).resolve().parents[2]


def published_store(tmp_path: Path, name: str, versions: tuple[str, ...]) -> Path:
    """A real version store for the `arka` catalogue, produced by the service itself."""
    client, settings, _ = make_client(tmp_path / name)
    for version in versions:
        assert client.post("/api/v1/catalogs/arka/versions", json={"version": version}).status_code == 201
    return CatalogVersionStore(settings.data_dir, "arka").path


def held(data_dir: Path) -> list[str]:
    return [record.version for record in CatalogVersionStore(data_dir, "arka").load()]


def test_a_backup_restores_into_an_empty_environment_byte_for_byte_per_version(tmp_path):
    source = published_store(tmp_path, "old", ("1.3.0", "1.9.0"))
    target = tmp_path / "fresh"
    result = restore_versions(source, target, "arka")
    assert result.added == ["1.3.0", "1.9.0"] and result.already_present == [] and result.written
    assert held(target) == ["1.3.0", "1.9.0"]
    assert [r.sha256 for r in CatalogVersionStore(target, "arka").load()] == [r.sha256 for r in CatalogVersionStore(source.parent, "arka").load()]


def test_a_restored_environment_serves_the_versions_it_was_given(tmp_path):
    source = published_store(tmp_path, "old", ("1.3.0",))
    client, settings, _ = make_client(tmp_path / "new")
    assert client.get("/api/v1/catalogs/arka/versions/1.3.0").status_code == 404
    restore_versions(source, settings.data_dir, "arka")
    # a restarted service reads the restored store
    client2, _, _ = make_client(tmp_path / "new")
    body = client2.get("/api/v1/catalogs/arka/versions/1.3.0")
    assert body.status_code == 200 and body.headers["x-catalog-sha256"] == body.json()["sha256"]


def test_restoring_twice_changes_nothing(tmp_path):
    source = published_store(tmp_path, "old", ("1.3.0", "1.9.0"))
    target = tmp_path / "fresh"
    restore_versions(source, target, "arka")
    before = CatalogVersionStore(target, "arka").path.read_bytes()
    again = restore_versions(source, target, "arka")
    assert again.added == [] and again.already_present == ["1.3.0", "1.9.0"] and not again.written
    assert CatalogVersionStore(target, "arka").path.read_bytes() == before


def test_existing_versions_are_kept_and_missing_ones_are_added_in_semver_order(tmp_path):
    source = published_store(tmp_path, "old", ("1.3.0", "1.10.0"))
    target_dir = tmp_path / "target"
    target_source = published_store(tmp_path, "mid", ("1.9.0",))
    target_dir.mkdir()
    shutil.copy(target_source, target_dir / target_source.name)
    restore_versions(source, target_dir, "arka")
    assert held(target_dir) == ["1.3.0", "1.9.0", "1.10.0"]


def test_a_version_with_different_content_is_a_conflict_and_nothing_is_written(tmp_path):
    source = published_store(tmp_path, "old", ("1.3.0",))
    client, settings, _ = make_client(tmp_path / "new")
    client.post("/api/v1/catalogs/arka/versions", json={"version": "1.4.0"})
    # same version number, different content: register a component in the new environment, then publish 1.3.0
    client.post("/api/v1/catalogs/arka/components", json={
        "name": "ExtraBadge", "description": "A badge.", "version": "1.0.0",
        "schema": {"properties": {"text": {"$ref": "common_types.json#/$defs/DynamicString"}}, "required": ["text"]},
        "renderer": {"renderer_id": "custom.badge"},
    })
    assert client.post("/api/v1/catalogs/arka/versions", json={"version": "1.3.0"}).status_code == 201
    before = CatalogVersionStore(settings.data_dir, "arka").path.read_bytes()
    with pytest.raises(RestoreRefused, match="immutable"):
        restore_versions(source, settings.data_dir, "arka")
    assert CatalogVersionStore(settings.data_dir, "arka").path.read_bytes() == before


def test_an_altered_backup_is_refused_before_anything_is_written(tmp_path):
    source = published_store(tmp_path, "old", ("1.3.0",))
    doc = json.loads(source.read_text())
    doc["versions"][0]["document"]["title"] = "tampered"
    source.write_text(json.dumps(doc))
    target = tmp_path / "fresh"
    with pytest.raises(RestoreRefused, match="not a valid version store"):
        restore_versions(source, target, "arka")
    assert not (target / "catalog_versions.arka.json").exists()


def test_a_backup_of_another_catalogue_is_refused(tmp_path):
    client, settings, _ = make_client(tmp_path / "old")
    client.post("/api/v1/catalogs/default/versions", json={"version": "1.0.0"})
    default_store = CatalogVersionStore(settings.data_dir, "default").path
    target = tmp_path / "arka_env"
    with pytest.raises(RestoreRefused, match="not 'arka'"):
        restore_versions(default_store, target, "arka")
    assert not (target / "catalog_versions.arka.json").exists()


def test_versions_whose_catalogue_ids_differ_still_restore(tmp_path):
    """ARKA's catalogue id embeds the version (`urn:arka:catalog:analytics:<version>`), so one store holds many ids.
    Identity is the slug the frozen document records, not the id (found by restoring the real ARKA store)."""
    source = published_store(tmp_path, "old", ("1.3.0", "1.9.0"))
    doc = json.loads(source.read_text())
    for record in doc["versions"]:
        record["catalog_id"] = f"urn:arka:catalog:analytics:{record['version']}"
    source.write_text(json.dumps(doc))
    result = restore_versions(source, tmp_path / "fresh", "arka")
    assert result.added == ["1.3.0", "1.9.0"]


def test_a_status_that_differs_is_reported_and_the_targets_is_kept(tmp_path, capsys):
    source = published_store(tmp_path, "old", ("1.3.0", "1.9.0"))
    target = tmp_path / "fresh"
    restore_versions(source, target, "arka")
    # the backup says 1.3.0 is deprecated; the target still holds it as published
    doc = json.loads(source.read_text())
    doc["versions"][0]["status"] = "deprecated"
    doc["versions"][0]["deprecation"] = {"reason": "superseded", "deprecated_at": "2026-01-01T00:00:00Z"}
    source.write_text(json.dumps(doc))
    result = restore_versions(source, target, "arka")
    assert result.status_differs == ["1.3.0"] and not result.written
    assert main(["--from", str(source), "--slug", "arka", "--data-dir", str(target)]) == 0
    assert "status was kept for 1.3.0" in capsys.readouterr().out
    assert {r.version: r.status for r in CatalogVersionStore(target, "arka").load()}["1.3.0"] == "published"


def test_the_success_message_warns_about_a_running_service(tmp_path, capsys):
    source = published_store(tmp_path, "old", ("1.3.0",))
    assert main(["--from", str(source), "--slug", "arka", "--data-dir", str(tmp_path / "fresh")]) == 0
    assert "no service is running" in capsys.readouterr().out


@pytest.mark.parametrize("slug", ["", "Arka", "../x", "a b", "-arka"])
def test_a_bad_slug_is_refused(tmp_path, slug):
    source = published_store(tmp_path, "old", ("1.3.0",))
    with pytest.raises(RestoreRefused, match="slug"):
        restore_versions(source, tmp_path / "fresh", slug)


def test_a_missing_or_empty_source_is_refused(tmp_path):
    with pytest.raises(RestoreRefused, match="does not exist"):
        restore_versions(tmp_path / "nope.json", tmp_path / "fresh", "arka")
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"format_version": 1, "versions": []}))
    with pytest.raises(RestoreRefused, match="holds no versions"):
        restore_versions(empty, tmp_path / "fresh", "arka")


def test_a_corrupt_target_is_not_touched(tmp_path):
    source = published_store(tmp_path, "old", ("1.3.0",))
    target = tmp_path / "fresh"
    target.mkdir()
    bad = target / "catalog_versions.arka.json"
    bad.write_text("{not json")
    with pytest.raises(RestoreRefused, match="not touched"):
        restore_versions(source, target, "arka")
    assert bad.read_text() == "{not json"


def test_dry_run_reports_and_writes_nothing(tmp_path):
    source = published_store(tmp_path, "old", ("1.3.0",))
    target = tmp_path / "fresh"
    result = restore_versions(source, target, "arka", dry_run=True)
    assert result.added == ["1.3.0"] and not result.written
    assert not (target / "catalog_versions.arka.json").exists()


def test_the_command_line_exit_codes(tmp_path, capsys):
    source = published_store(tmp_path, "old", ("1.3.0",))
    target = tmp_path / "fresh"
    assert main(["--from", str(source), "--slug", "arka", "--data-dir", str(target)]) == 0
    assert "added: 1.3.0" in capsys.readouterr().out
    assert main(["--from", str(tmp_path / "missing.json"), "--slug", "arka", "--data-dir", str(target)]) == 1
    assert "refused" in capsys.readouterr().err


def test_the_restored_store_is_private_to_the_service_user(tmp_path):
    source = published_store(tmp_path, "old", ("1.3.0",))
    target = tmp_path / "fresh"
    restore_versions(source, target, "arka")
    assert (CatalogVersionStore(target, "arka").path.stat().st_mode & 0o777) == 0o600


# ---- deployment files ---------------------------------------------------------------------------------------
def test_the_compose_example_limits_resources_and_stays_hardened():
    text = (ROOT / "docker-compose.example.yml").read_text()
    for needle in ("cpus:", "mem_limit:", "pids_limit:", "read_only: true", "cap_drop:", "no-new-privileges:true", "init: true"):
        assert needle in text, needle
    assert "CATALOG_AUTH_MODE: writes" in text


def test_the_ci_workflow_validates_the_compose_file_and_the_restore_tool_runs_in_the_image():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "docker compose" in text and "app.ops.restore" in text
