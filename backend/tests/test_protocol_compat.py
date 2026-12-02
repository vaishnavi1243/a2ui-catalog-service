"""A2UI v1.0 compatibility: standard entries must be the official definitions, untouched."""

import pytest
from a2ui.core.basic_catalog import BasicCatalog

OFFICIAL = BasicCatalog("1.0").to_json()


def test_standard_schemas_identical_to_official(service):
    for name, schema in OFFICIAL["components"].items():
        assert service.document["components"][name] == schema


def test_official_functions_and_defs_preserved(service):
    doc = service.document
    assert doc["functions"] == OFFICIAL["functions"]
    assert doc["$defs"]["Weight"] == OFFICIAL["$defs"]["Weight"]
    assert doc["$schema"] == OFFICIAL["$schema"]


def test_custom_components_use_official_common_types(service):
    for name in ("KpiCard", "RevenueChart", "DataTable"):
        schema = service.document["components"][name]
        assert schema["properties"]["component"] == {"const": name}
        assert "component" in schema["required"]
        text = str(schema)
        assert "common_types.json#/$defs/Dynamic" in text


def test_all_examples_valid_against_catalog(service):
    count = 0
    for d in service.registry.list():
        for ex in d.examples:
            res = service.validator.validate_component(ex.component)
            assert res.valid, (d.name, ex.title, res.errors)
            count += 1
    assert count >= 20


def test_full_surface_message_flow_valid(service, settings):
    msgs = [
        {"version": "1.0", "createSurface": {"surfaceId": "s1", "catalogId": settings.catalog_id}},
        {"version": "1.0", "updateComponents": {"surfaceId": "s1", "components": [
            {"id": "root", "component": "Column", "children": ["kpi", "chart", "table"]},
            {"id": "kpi", "component": "KpiCard", "label": "Revenue", "value": "$1M"},
            {"id": "chart", "component": "RevenueChart", "data": {"@path": "/rev"}},
            {"id": "table", "component": "DataTable", "columns": [{"key": "a", "header": "A"}], "rows": {"@path": "/rows"}},
        ]}},
    ]
    res = service.validator.validate_payload(msgs)
    assert res.valid, res.errors
    assert res.checked_components == 4


def test_wrong_protocol_version_rejected(service):
    res = service.validator.validate_payload({"version": "0.9", "updateComponents": {"surfaceId": "s", "components": [{"id": "root", "component": "Divider"}]}})
    assert not res.valid and any(e.code == "invalid_version" for e in res.errors)
