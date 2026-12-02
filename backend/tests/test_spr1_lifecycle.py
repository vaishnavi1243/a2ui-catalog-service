"""SPR 1: custom component lifecycle (draft -> published -> deprecated), immutable revisions, store format 2."""

import copy
import json
from pathlib import Path

import pytest

from app.catalog import store as store_module
from app.catalog.hashing import sha256_of
from app.catalog.models import STATUS_CARD_EXAMPLE
from app.catalog.store import StoreCorruptedError, definition_sha256
from tests.conftest import ACME_SLUG, build_hub3, restart3

SLUGS = ["default", "arka", ACME_SLUG]
FILES = {"default": "custom_components.json"}


def base(slug):
    return f"/api/v1/catalogs/{slug}"


def card(name="StatusCard", version="1.0.0", description=None, **over):
    body = copy.deepcopy(STATUS_CARD_EXAMPLE)
    body["name"], body["version"] = name, version
    if description:
        body["description"] = description
    for ex in body["examples"]:
        ex["component"]["component"] = name
    body.update(over)
    return body


def use(name="StatusCard"):
    return {"id": "s", "component": name, "title": "API", "status": "ok"}


@pytest.fixture(params=SLUGS)
def slug(request):
    return request.param


def store_path(settings, slug):
    return settings.data_dir / FILES.get(slug, f"custom_components.{slug}.json")


# ---- drafts are not in the catalogue -------------------------------------------------------------------
def test_a_draft_is_stored_but_not_in_the_catalogue(client3, slug):
    p = base(slug)
    live_before = client3.get(p).json()
    r = client3.post(f"{p}/drafts", json=card())
    assert r.status_code == 201 and r.headers["location"] == f"{p}/drafts/StatusCard"
    body = r.json()
    assert (body["name"], body["version"], body["status"]) == ("StatusCard", "1.0.0", "draft")
    assert body["created_at"].endswith("Z") and body["updated_at"] == body["created_at"]
    assert body["definition"]["name"] == "StatusCard" and body["definition"]["schema"] == STATUS_CARD_EXAMPLE["schema"]
    assert client3.get(f"{p}/drafts/StatusCard").json() == body
    assert client3.get(f"{p}/drafts").json() == {"total": 1, "drafts": [body]}
    # not live anywhere
    assert client3.get(p).json() == live_before
    assert client3.get(f"{p}/components/StatusCard").status_code == 404
    assert "StatusCard" not in [c["name"] for c in client3.get(f"{p}/components").json()["components"]]
    assert "StatusCard" not in json.dumps(client3.get(f"{p}/schema").json())
    assert "StatusCard" not in client3.get(f"{p}/instructions").text
    assert client3.post(f"{p}/validate", json={"component": use()}).json()["valid"] is False
    assert client3.get(f"{p}/components/StatusCard/history").status_code == 404


def test_draft_crud(client3):
    p = base("default")
    client3.post(f"{p}/drafts", json=card())
    dup = client3.post(f"{p}/drafts", json=card())
    assert dup.status_code == 409 and dup.json()["code"] == "draft_exists"
    r = client3.put(f"{p}/drafts/StatusCard", json=card(version="1.0.1", description="changed"))
    assert r.status_code == 200 and r.json()["version"] == "1.0.1" and r.json()["definition"]["description"] == "changed"
    assert r.json()["created_at"] <= r.json()["updated_at"]
    mismatch = client3.put(f"{p}/drafts/StatusCard", json=card(name="Other"))
    assert mismatch.status_code == 422 and mismatch.json()["code"] == "draft_name_mismatch"
    assert client3.put(f"{p}/drafts/Nope", json=card(name="Nope")).json()["code"] == "draft_not_found"
    assert client3.get(f"{p}/drafts/Nope").json()["code"] == "draft_not_found"
    assert client3.post(f"{p}/drafts/Nope/publish").json()["code"] == "draft_not_found"
    assert client3.delete(f"{p}/drafts/StatusCard").status_code == 204
    assert client3.delete(f"{p}/drafts/StatusCard").status_code == 404
    assert client3.get(f"{p}/drafts").json() == {"total": 0, "drafts": []}


def test_a_draft_is_checked_when_created_and_when_replaced(client3):
    p = base("default")
    bad = card(schema={"properties": {"id": {"type": "string"}}})
    r = client3.post(f"{p}/drafts", json=bad)
    assert r.status_code == 422 and r.json()["code"] == "invalid_component_definition"
    assert client3.post(f"{p}/drafts", json={"name": "x"}).status_code == 422
    client3.post(f"{p}/drafts", json=card())
    assert client3.put(f"{p}/drafts/StatusCard", json=bad | {"name": "StatusCard"}).status_code == 422
    assert client3.get(f"{p}/drafts/StatusCard").json()["definition"]["schema"] == STATUS_CARD_EXAMPLE["schema"]


def test_draft_names_cannot_take_builtin_or_equal_published_versions(client3):
    p = base("default")
    assert client3.post(f"{p}/drafts", json=card(name="Text")).json()["code"] == "component_exists"
    client3.post(f"{p}/components", json=card())
    for same_or_lower in ("1.0.0", "0.9.0"):
        r = client3.post(f"{p}/drafts", json=card(version=same_or_lower))
        assert r.status_code == 409 and r.json()["code"] == "component_version_not_higher"
    assert client3.post(f"{p}/drafts", json=card(version="1.0.1")).status_code == 201
    client_arka = client3.post(f"{base('arka')}/drafts", json=card(name="KpiCard"))
    assert client_arka.status_code == 409 and client_arka.json()["code"] == "component_exists"


# ---- publish ------------------------------------------------------------------------------------------
def test_publish_makes_the_component_live_and_records_a_revision(client3, slug):
    p = base(slug)
    client3.post(f"{p}/drafts", json=card())
    r = client3.post(f"{p}/drafts/StatusCard/publish")
    assert r.status_code == 201 and r.headers["location"] == f"{p}/components/StatusCard"
    assert (r.json()["name"], r.json()["source"], r.json()["version"]) == ("StatusCard", "api", "1.0.0")
    assert client3.get(f"{p}/components/StatusCard").json() == r.json()
    assert client3.get(f"{p}/drafts").json()["total"] == 0  # the draft is consumed
    assert client3.post(f"{p}/validate", json={"component": use()}).json()["valid"] is True
    assert "StatusCard" in client3.get(f"{p}/schema").json()["catalog"]["components"]
    assert "### StatusCard" in client3.get(f"{p}/instructions").text
    history = client3.get(f"{p}/components/StatusCard/history").json()
    assert history["name"] == "StatusCard" and history["live_version"] == "1.0.0"
    (rev,) = history["revisions"]
    assert set(rev) == {"version", "status", "sha256", "published_at", "deprecated_at", "deprecation"}
    assert (rev["version"], rev["status"], rev["deprecated_at"], rev["deprecation"]) == ("1.0.0", "published", None, None)
    detail = client3.get(f"{p}/components/StatusCard/versions/1.0.0").json()
    assert detail["sha256"] == rev["sha256"] and detail["component"] == r.json()
    assert client3.get(f"{p}/components/StatusCard/versions/9.9.9").json()["code"] == "component_version_not_found"
    assert client3.get(f"{p}/components/Nope/versions/1.0.0").json()["code"] == "component_not_found"


def test_component_sha256_is_over_the_canonical_json_of_its_definition(client3, hub3):
    p = base("default")
    client3.post(f"{p}/drafts", json=card())
    client3.post(f"{p}/drafts/StatusCard/publish")
    rev = client3.get(f"{p}/components/StatusCard/history").json()["revisions"][0]
    definition = hub3.get("default").registry.get("StatusCard")
    assert rev["sha256"] == definition_sha256(definition) == sha256_of(definition.model_dump(mode="json", by_alias=True, exclude={"deprecation"}))


def test_publish_validates_exactly_like_post_components_and_changes_nothing_on_failure(client3, settings):
    p = base("default")
    ex = card()
    ex["examples"][0]["component"]["status"] = "fine"  # not in the enum: passes the structural check, fails in the catalogue
    assert client3.post(f"{p}/drafts", json=ex).status_code == 201
    live = client3.get(p).json()
    r = client3.post(f"{p}/drafts/StatusCard/publish")
    assert r.status_code == 422 and r.json()["code"] == "invalid_component_definition"
    assert client3.post(f"{p}/components", json=ex).status_code == 422  # the same verdict
    assert client3.get(p).json() == live and client3.get(f"{p}/drafts/StatusCard").status_code == 200
    assert client3.get(f"{p}/components/StatusCard/history").status_code == 404


def test_a_new_version_replaces_the_live_one_and_old_revisions_stay(client3, slug):
    p = base(slug)
    client3.post(f"{p}/components", json=card())
    v1 = client3.get(f"{p}/components/StatusCard").json()
    client3.post(f"{p}/drafts", json=card(version="1.1.0", description="Better card."))
    assert client3.get(f"{p}/components/StatusCard").json() == v1  # still the old one until published
    r = client3.post(f"{p}/drafts/StatusCard/publish")
    assert r.status_code == 201 and r.json()["version"] == "1.1.0" and r.json()["description"] == "Better card."
    assert client3.get(f"{p}/components/StatusCard").json()["version"] == "1.1.0"
    history = client3.get(f"{p}/components/StatusCard/history").json()
    assert history["live_version"] == "1.1.0" and [r["version"] for r in history["revisions"]] == ["1.0.0", "1.1.0"]
    assert client3.get(f"{p}/components/StatusCard/versions/1.0.0").json()["component"] == v1
    assert len([c for c in client3.get(f"{p}/components").json()["components"] if c["name"] == "StatusCard"]) == 1


def test_publish_is_idempotent_for_identical_live_content(client3):
    p = base("default")
    client3.post(f"{p}/drafts", json=card())
    client3.post(f"{p}/components", json=card())  # published directly, with the same content
    r = client3.post(f"{p}/drafts/StatusCard/publish")
    assert r.status_code == 200 and r.json()["version"] == "1.0.0"
    assert client3.get(f"{p}/drafts").json()["total"] == 0
    assert len(client3.get(f"{p}/components/StatusCard/history").json()["revisions"]) == 1


def test_a_published_name_and_version_cannot_be_republished_with_other_content(client3):
    p = base("default")
    client3.post(f"{p}/drafts", json=card())
    client3.post(f"{p}/components", json=card(description="the content"))
    r = client3.post(f"{p}/drafts/StatusCard/publish")  # same version, different content
    assert r.status_code == 409 and r.json()["code"] == "component_version_immutable"
    assert client3.get(f"{p}/components/StatusCard").json()["description"] == "the content"
    assert client3.get(f"{p}/drafts/StatusCard").status_code == 200  # the draft is kept for the author to fix


def test_immutability_survives_deleting_the_component(client3, slug):
    p = base(slug)
    client3.post(f"{p}/components", json=card(description="v1 content"))
    rev = client3.get(f"{p}/components/StatusCard/history").json()["revisions"][0]
    assert client3.delete(f"{p}/components/StatusCard").status_code == 204
    history = client3.get(f"{p}/components/StatusCard/history").json()
    assert history["live_version"] is None and history["revisions"] == [rev]  # the revision is never erased
    assert client3.get(f"{p}/components/StatusCard/versions/1.0.0").json()["component"]["description"] == "v1 content"
    client3.post(f"{p}/drafts", json=card(description="other content"))
    r = client3.post(f"{p}/drafts/StatusCard/publish")
    assert r.status_code == 409 and r.json()["code"] == "component_version_immutable"
    again = client3.post(f"{p}/components", json=card(description="other content"))
    assert again.status_code == 409 and again.json()["code"] == "component_version_immutable"
    assert client3.get(f"{p}/components/StatusCard").status_code == 404
    assert client3.post(f"{p}/components", json=card(description="v1 content")).status_code == 201  # identical content may return
    assert client3.post(f"{p}/components", json=card(version="1.0.1", description="other content")).status_code == 409  # exists now
    client3.delete(f"{p}/components/StatusCard")
    assert client3.post(f"{p}/components", json=card(version="1.0.1", description="other content")).status_code == 201


def test_editing_or_deleting_drafts_never_alters_a_published_revision_or_the_live_catalogue(client3, slug):
    p = base(slug)
    client3.post(f"{p}/components", json=card())
    client3.post(f"{p}/versions", json={"version": "1.0.0"})
    live = client3.get(p).json()
    history = client3.get(f"{p}/components/StatusCard/history").json()
    revision = client3.get(f"{p}/components/StatusCard/versions/1.0.0").json()
    snapshot = client3.get(f"{p}/versions/1.0.0").json()

    client3.post(f"{p}/drafts", json=card(version="2.0.0", description="draft one"))
    for i in range(3):
        assert client3.put(f"{p}/drafts/StatusCard", json=card(version=f"2.0.{i}", description=f"edit {i}")).status_code == 200
        assert client3.get(p).json() == live
    assert client3.put(f"{p}/drafts/StatusCard", json=card(version="1.0.0")).status_code == 409  # not higher than the live one
    assert client3.delete(f"{p}/drafts/StatusCard").status_code == 204

    assert client3.get(p).json() == live
    assert client3.get(f"{p}/components/StatusCard/history").json() == history
    assert client3.get(f"{p}/components/StatusCard/versions/1.0.0").json() == revision
    assert client3.get(f"{p}/versions/1.0.0").json() == snapshot
    assert client3.get(f"{p}/components/StatusCard").json()["version"] == "1.0.0"


# ---- deprecation --------------------------------------------------------------------------------------
def test_deprecation_marks_the_component_but_keeps_it_valid(client3, slug):
    p = base(slug)
    client3.post(f"{p}/components", json=card())
    client3.post(f"{p}/components", json=card(name="StatusCardV2"))
    r = client3.post(f"{p}/components/StatusCard/deprecate", json={"reason": "Superseded.", "replaced_by": "StatusCardV2"})
    assert r.status_code == 200
    notice = r.json()["deprecation"]
    assert notice["reason"] == "Superseded." and notice["replaced_by"] == "StatusCardV2" and notice["deprecated_at"].endswith("Z")
    assert client3.get(f"{p}/components/StatusCard").json()["deprecation"] == notice
    meta = client3.get(p).json()["x-catalogService"]["components"]["StatusCard"]
    assert meta["deprecated"] is True and meta["deprecation"] == notice
    assert "deprecated" not in client3.get(p).json()["x-catalogService"]["components"]["StatusCardV2"]
    text = client3.get(f"{p}/instructions").text
    assert "DEPRECATED: Superseded. Use StatusCardV2 instead." in text
    assert client3.post(f"{p}/validate", json={"component": use()}).json()["valid"] is True
    assert "StatusCard" in [c["name"] for c in client3.get(f"{p}/components").json()["components"]]
    (rev,) = client3.get(f"{p}/components/StatusCard/history").json()["revisions"]
    assert rev["status"] == "deprecated" and rev["deprecation"] == notice and rev["deprecated_at"] == notice["deprecated_at"]
    assert client3.get(f"{p}/components/StatusCard/versions/1.0.0").json()["status"] == "deprecated"
    assert "deprecation" not in client3.get(f"{p}/components/StatusCardV2").json()


def test_deprecation_errors(client3):
    p = base("default")
    client3.post(f"{p}/components", json=card())
    assert client3.post(f"{p}/components/Nope/deprecate", json={"reason": "x"}).json()["code"] == "component_not_found"
    assert client3.post(f"{p}/components/StatusCard/deprecate", json={}).status_code == 422
    for target in ("Nope", "StatusCard"):
        r = client3.post(f"{p}/components/StatusCard/deprecate", json={"reason": "x", "replaced_by": target})
        assert r.status_code == 422 and r.json()["code"] == "invalid_replacement"
    assert "deprecation" not in client3.get(f"{p}/components/StatusCard").json()
    assert client3.post(f"{p}/components/StatusCard/deprecate", json={"reason": "x"}).status_code == 200
    again = client3.post(f"{p}/components/StatusCard/deprecate", json={"reason": "y"})
    assert again.status_code == 409 and again.json()["code"] == "component_already_deprecated"


@pytest.mark.parametrize("slug_, name", [("default", "Text"), ("default", "Button"), ("arka", "KpiCard"), ("arka", "Column")])
def test_standard_and_developer_components_cannot_be_deprecated(client3, slug_, name):
    p = base(slug_)
    before = client3.get(p).json()
    r = client3.post(f"{p}/components/{name}/deprecate", json={"reason": "x"})
    assert r.status_code == 403 and r.json()["code"] == "component_read_only"
    assert client3.get(p).json() == before
    history = client3.get(f"{p}/components/{name}/history")
    assert history.status_code == 200 and history.json()["revisions"] == []  # no managed history for built-ins
    assert client3.delete(f"{p}/components/{name}").status_code == 403


def test_deprecating_leaves_other_catalogues_and_published_versions_alone(client3):
    client3.post(f"{base('default')}/components", json=card())
    client3.post(f"{base('default')}/versions", json={"version": "1.0.0"})
    arka_hash = sha256_of(client3.get(base("arka")).json())
    snapshot = client3.get(f"{base('default')}/versions/1.0.0").json()
    client3.post(f"{base('default')}/components/StatusCard/deprecate", json={"reason": "x"})
    assert sha256_of(client3.get(base("arka")).json()) == arka_hash
    assert client3.get(f"{base('default')}/versions/1.0.0").json() == snapshot
    assert "deprecated" not in json.dumps(snapshot["document"]["x-catalogService"]["components"]["StatusCard"])
    r = client3.post(f"{base('default')}/versions", json={"version": "1.0.0"})
    assert r.status_code == 409  # the live document changed (deprecation), the snapshot did not


def test_the_legacy_paths_do_not_expose_the_new_field(client3):
    client3.post(f"{base('default')}/components", json=card())
    client3.post(f"{base('default')}/components/StatusCard/deprecate", json={"reason": "x"})
    assert "deprecation" not in client3.get("/api/v1/catalog/components/StatusCard").json()
    assert all("deprecation" not in c for c in client3.get("/api/v1/catalog/components").json()["components"])
    assert "deprecation" in client3.get(f"{base('default')}/components/StatusCard").json()


# ---- persistence ------------------------------------------------------------------------------------
def test_drafts_history_and_deprecation_survive_a_restart(settings, slug):
    hub, client = restart3(settings)
    p = base(slug)
    client.post(f"{p}/components", json=card())
    client.post(f"{p}/drafts", json=card(version="1.1.0", description="next"))
    client.post(f"{p}/drafts", json=card(name="Other"))
    client.post(f"{p}/components/StatusCard/deprecate", json={"reason": "r"})
    doc = json.loads(store_path(settings, slug).read_text())
    assert doc["format_version"] == 2 and set(doc) == {"format_version", "components", "drafts", "history"}
    before = {u: client.get(f"{p}{u}").json() for u in
              ("/drafts", "/components/StatusCard", "/components/StatusCard/history", "/components/StatusCard/versions/1.0.0")}
    hub2, client2 = restart3(settings)
    after = {u: client2.get(f"{p}{u}").json() for u in before}
    assert after == before
    assert client2.post(f"{p}/drafts/StatusCard/publish").status_code == 201  # a restored draft publishes
    assert client2.get(f"{p}/components/StatusCard").json()["version"] == "1.1.0"
    hub3_, client3_ = restart3(settings)
    assert [r["version"] for r in client3_.get(f"{p}/components/StatusCard/history").json()["revisions"]] == ["1.0.0", "1.1.0"]
    assert client3_.get(f"{p}/components/StatusCard").json()["version"] == "1.1.0"


def test_a_format_1_store_loads_as_published_and_upgrades_on_the_next_write(settings):
    settings.data_dir.mkdir(parents=True)
    path = settings.data_dir / "custom_components.json"
    legacy_component = {k: v for k, v in card().items() if k != "examples"} | {"examples": card()["examples"]}
    from app.catalog.definitions import build_definition
    from app.catalog.models import ComponentCreate

    definition = build_definition(ComponentCreate.model_validate(legacy_component))
    path.write_text(json.dumps({"format_version": 1, "components": [definition.model_dump(mode="json", by_alias=True, exclude={"kind", "source"})]}))
    hub, client = restart3(settings)
    p = base("default")
    assert client.get(f"{p}/components/StatusCard").json()["source"] == "api"
    (rev,) = client.get(f"{p}/components/StatusCard/history").json()["revisions"]
    assert rev["status"] == "published" and rev["version"] == "1.0.0"
    assert json.loads(path.read_text())["format_version"] == 1  # reading changed nothing
    client.post(f"{p}/drafts", json=card(name="Next"))
    assert json.loads(path.read_text())["format_version"] == 2
    hub2, client2 = restart3(settings)
    assert client2.get(f"{p}/components/StatusCard/history").json()["revisions"][0]["version"] == "1.0.0"
    assert client2.get(f"{p}/drafts").json()["total"] == 1


def test_a_corrupted_format_2_store_refuses_to_start(settings):
    hub, client = restart3(settings)
    p = base("default")
    client.post(f"{p}/components", json=card())
    client.post(f"{p}/drafts", json=card(name="Next"))
    path = settings.data_dir / "custom_components.json"
    good = json.loads(path.read_text())

    def mutated(fn):
        doc = copy.deepcopy(good)
        fn(doc)
        return json.dumps(doc)

    cases = [
        mutated(lambda d: d.pop("drafts")), mutated(lambda d: d.pop("history")), mutated(lambda d: d.update(drafts={})),
        mutated(lambda d: d.update(history=[])), mutated(lambda d: d["drafts"].append(5)),
        mutated(lambda d: d["drafts"].append(copy.deepcopy(d["drafts"][0]))),
        mutated(lambda d: d["drafts"][0].update(name="Different")),
        mutated(lambda d: d["history"]["StatusCard"][0].update(sha256="0" * 64)),
        mutated(lambda d: d["history"]["StatusCard"][0]["definition"].update(description="altered")),
        mutated(lambda d: d["history"]["StatusCard"].append(copy.deepcopy(d["history"]["StatusCard"][0]))),
        mutated(lambda d: d["components"][0].update(description="edited live copy")),
        mutated(lambda d: d["history"].update(Broken="x")),
    ]
    for text in cases:
        path.write_text(text)
        with pytest.raises(StoreCorruptedError, match="custom component store"):
            build_hub3(settings)
        assert path.read_text() == text
    path.write_text(json.dumps(good))
    build_hub3(settings)


def test_a_failed_write_leaves_drafts_history_and_registry_unchanged(settings, client3, monkeypatch):
    p = base("default")
    client3.post(f"{p}/components", json=card())
    client3.post(f"{p}/drafts", json=card(version="1.1.0"))
    path = store_path(settings, "default")
    before = path.read_text()
    live = client3.get(p).json()

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(store_module.os, "replace", boom)
    for method, url, body in [
        ("post", f"{p}/drafts", card(name="Another")), ("put", f"{p}/drafts/StatusCard", card(version="1.2.0")),
        ("delete", f"{p}/drafts/StatusCard", None), ("post", f"{p}/drafts/StatusCard/publish", None),
        ("post", f"{p}/components/StatusCard/deprecate", {"reason": "x"}),
    ]:
        r = getattr(client3, method)(url, **({"json": body} if body is not None else {}))
        assert r.status_code == 500 and r.json()["code"] == "persistence_error", (method, url)
    assert path.read_text() == before and client3.get(p).json() == live
    assert client3.get(f"{p}/drafts").json()["total"] == 1 and "deprecation" not in client3.get(f"{p}/components/StatusCard").json()
    monkeypatch.undo()
    assert client3.post(f"{p}/drafts/StatusCard/publish").status_code == 201


def test_lifecycle_state_is_per_catalogue(client3):
    client3.post(f"{base('default')}/drafts", json=card())
    client3.post(f"{base(ACME_SLUG)}/components", json=card())
    assert client3.get(f"{base(ACME_SLUG)}/drafts").json()["total"] == 0
    assert client3.get(f"{base('arka')}/components/StatusCard").status_code == 404
    assert client3.get(f"{base('default')}/components/StatusCard").status_code == 404
    assert client3.get(f"{base(ACME_SLUG)}/components/StatusCard/history").status_code == 200
    assert client3.get(f"{base('default')}/components/StatusCard/history").status_code == 404
