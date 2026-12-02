import pytest


def codes(res):
    return {e.code for e in res.errors}


def test_valid_custom_component(service):
    assert service.validator.validate_component({"id": "k", "component": "KpiCard", "label": "A", "value": "1"}).valid


def test_unknown_component_rejected_with_suggestion(service):
    res = service.validator.validate_component({"id": "k", "component": "KpiCrad"})
    assert codes(res) == {"unknown_component"} and "KpiCard" in res.errors[0].message


def test_missing_required(service):
    res = service.validator.validate_component({"id": "k", "component": "KpiCard", "label": "A"})
    assert codes(res) == {"missing_required_property"} and res.errors[0].path == "/value"


def test_unsupported_property_rejected_custom_and_standard(service):
    for comp in ({"id": "k", "component": "KpiCard", "label": "A", "value": "1", "color": "red"},
                 {"id": "t", "component": "Text", "text": "hi", "color": "red"}):
        res = service.validator.validate_component(comp)
        assert codes(res) == {"unsupported_property"} and res.errors[0].path == "/color"


def test_type_and_enum_errors(service):
    res = service.validator.validate_component({"id": "k", "component": "KpiCard", "label": 5, "value": "1", "trend": "sideways"})
    assert codes(res) == {"type_mismatch", "invalid_enum_value"}


def test_nested_type_errors_in_data_table(service):
    res = service.validator.validate_component({"id": "t", "component": "DataTable", "columns": [{"key": "a"}], "rows": []})
    assert not res.valid and any("header" in e.message for e in res.errors)


def test_non_object_and_missing_name(service):
    assert codes(service.validator.validate_component("x")) == {"type_mismatch"}
    assert codes(service.validator.validate_component({"id": "x"})) == {"missing_required_property"}


def test_payload_duplicate_ids_and_paths(service):
    msg = {"version": "1.0", "updateComponents": {"surfaceId": "s", "components": [
        {"id": "root", "component": "Divider"}, {"id": "root", "component": "Divider"},
        {"id": "x", "component": "Nope"}]}}
    res = service.validator.validate_payload([msg])
    assert {"duplicate_id", "unknown_component"} <= codes(res)
    assert any(e.path == "/0/updateComponents/components/2/component" for e in res.errors)


def test_payload_catalog_mismatch(service):
    res = service.validator.validate_payload({"version": "1.0", "createSurface": {"surfaceId": "s", "catalogId": "https://other/catalog.json"}})
    assert "catalog_mismatch" in codes(res)


def test_unknown_message(service):
    assert "unknown_message" in codes(service.validator.validate_payload({"version": "1.0", "bogus": {}}))


def test_validator_sees_runtime_registered_component(service):
    from tests.test_registry import make

    assert not service.validator.validate_component({"id": "b", "component": "Badge", "text": "x"}).valid
    service.registry.register(make())
    assert service.validator.validate_component({"id": "b", "component": "Badge", "text": "x"}).valid


def test_v1_data_binding_uses_at_path(service):
    ok = {"id": "k", "component": "KpiCard", "label": {"@path": "/a"}, "value": "1"}
    old_style = {"id": "k", "component": "KpiCard", "label": {"path": "/a"}, "value": "1"}  # v0.9 syntax
    assert service.validator.validate_component(ok).valid
    assert not service.validator.validate_component(old_style).valid


def test_component_ids_must_be_identifiers(service):
    res = service.validator.validate_component({"id": "kpi-card", "component": "KpiCard", "label": "a", "value": "1"})
    assert not res.valid and "UAX" in res.errors[0].message
