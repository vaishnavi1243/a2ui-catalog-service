import json

import pytest
from a2ui.core.basic_catalog import BasicCatalog
from a2ui.core.catalog import Catalog
from jsonschema import Draft202012Validator

from app.catalog.builder import EXTENSION_KEY


def test_catalog_shape(service, settings):
    doc = service.document
    assert doc["catalogId"] == settings.catalog_id == doc["$id"]
    assert doc["protocolVersion"] == "1.0"
    assert doc["instructions"] and set(doc["components"]) == set(service.registry.names())
    assert set(doc["functions"]) == set(BasicCatalog("1.0").to_json()["functions"])
    json.dumps(doc)  # serialisable


def test_any_component_union_derived_from_registry(service):
    refs = {r["$ref"].rsplit("/", 1)[1] for r in service.document["$defs"]["anyComponent"]["oneOf"]}
    assert refs == set(service.registry.names())


def test_metadata_extension(service):
    ext = service.document[EXTENSION_KEY]
    assert ext["counts"] == {"standard": 18, "custom": 3}
    assert ext["components"]["KpiCard"]["renderer"]["renderer_id"] == "custom.kpi-card"


def test_every_component_schema_is_valid_json_schema(service):
    for name, schema in service.document["components"].items():
        Draft202012Validator.check_schema(schema)


def test_sdk_accepts_generated_catalog(service):
    cat = Catalog.from_json(service.document)
    assert {"KpiCard", "RevenueChart", "DataTable", "Text"} <= set(cat.components)


def test_catalog_regenerates_after_registration(service):
    from tests.test_registry import make

    first = service.document
    service.registry.register(make())
    assert service.document is not first and "Badge" in service.document["$defs"]["anyComponent"]["oneOf"][-1]["$ref"]


def test_instructions_cover_all_components(service):
    text = service.instructions()
    for name in service.registry.names():
        assert f"### {name}" in text
    assert "Required properties" in text
