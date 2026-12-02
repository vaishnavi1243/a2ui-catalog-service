"""Whole-surface validation: lifecycle, root, references, reachability, ids, paths, functions, actions."""

import pytest

CATALOG_ID = None  # filled per test from the service


def msgs(service, comps, *, create=True):
    out = []
    if create:
        out.append({"version": "1.0", "createSurface": {"surfaceId": "s", "catalogId": service.document["catalogId"]}})
    out.append({"version": "1.0", "updateComponents": {"surfaceId": "s", "components": comps}})
    return out


def text(i, t="x"):
    return {"id": i, "component": "Text", "text": t}


def col(i, *children):
    return {"id": i, "component": "Column", "children": list(children)}


def codes(res):
    return [e.code for e in res.errors]


def only(res, code):
    found = [e for e in res.errors if e.code == code]
    assert found, (code, res.errors)
    return found


# ---- positive ------------------------------------------------------------------------
def test_valid_surface(service):
    res = service.validator.validate_payload(msgs(service, [col("root", "kpi", "t"), {"id": "kpi", "component": "KpiCard", "label": "a", "value": "b"}, text("t")]))
    assert res.valid and res.errors == [] and res.checked_components == 3


def test_valid_streamed_surface_across_messages(service):
    m = msgs(service, [col("root", "a")])
    m.append({"version": "1.0", "updateComponents": {"surfaceId": "s", "components": [text("a")]}})
    assert service.validator.validate_payload(m).valid


def test_valid_template_children_and_data_model(service):
    comps = [{"id": "root", "component": "List", "children": {"componentId": "row", "path": "/items"}}, text("row", {"@path": "name"})]
    m = msgs(service, comps) + [{"version": "1.0", "updateDataModel": {"surfaceId": "s", "path": "/items", "value": [{"name": "a"}]}}]
    assert service.validator.validate_payload(m).valid


def test_valid_functions_and_actions(service):
    comps = [
        {"id": "root", "component": "Button", "child": "t", "action": {"functionCall": {"@call": "openUrl", "args": {"url": "https://example.com"}}}},
        {"id": "t", "component": "Text", "text": {"@call": "formatString", "args": {"value": "Hi ${/name}"}}},
    ]
    assert service.validator.validate_payload(msgs(service, comps)).valid
    comps[0]["action"] = {"event": {"name": "submit"}}
    assert service.validator.validate_payload(msgs(service, comps)).valid


def test_empty_surface_is_legal_until_components_arrive(service):
    assert service.validator.validate_payload(msgs(service, [], create=True)[:1]).valid


# ---- root ----------------------------------------------------------------------------
def test_missing_root(service):
    res = service.validator.validate_payload(msgs(service, [text("a")]))
    e = only(res, "missing_root")[0]
    assert e.surface_id == "s" and "root" in e.message and e.path.endswith("/updateComponents/components")


# ---- references ----------------------------------------------------------------------
def test_dangling_child_reference(service):
    res = service.validator.validate_payload(msgs(service, [col("root", "a", "ghost"), text("a")]))
    e = only(res, "dangling_reference")[0]
    assert (e.component_id, e.reference, e.surface_id) == ("root", "ghost", "s")
    assert e.path == "/1/updateComponents/components/0/children/1"


@pytest.mark.parametrize("comp,field", [
    ({"id": "root", "component": "Button", "child": "ghost", "action": {"event": {"name": "x"}}}, "/child"),
    ({"id": "root", "component": "Card", "child": "ghost"}, "/child"),
    ({"id": "root", "component": "Tabs", "tabs": [{"title": "t", "child": "ghost"}]}, "/tabs/0/child"),
    ({"id": "root", "component": "List", "children": {"componentId": "ghost", "path": "/x"}}, "/children/componentId"),
])
def test_dangling_reference_in_each_reference_shape(service, comp, field):
    res = service.validator.validate_payload(msgs(service, [comp]))
    e = only(res, "dangling_reference")[0]
    assert e.reference == "ghost" and e.path.endswith(field)


def test_all_dangling_references_reported_not_just_first(service):
    res = service.validator.validate_payload(msgs(service, [col("root", "g1", "g2")]))
    assert sorted(e.reference for e in only(res, "dangling_reference")) == ["g1", "g2"]


# ---- reachability / cycles -----------------------------------------------------------
def test_orphan_component(service):
    res = service.validator.validate_payload(msgs(service, [col("root", "a"), text("a"), text("lonely")]))
    e = only(res, "orphan_component")
    assert [x.component_id for x in e] == ["lonely"] and e[0].path == "/1/updateComponents/components/2"


def test_self_reference(service):
    e = only(service.validator.validate_payload(msgs(service, [col("root", "root")])), "self_reference")[0]
    assert e.component_id == "root" and e.reference == "root"


def test_circular_reference(service):
    e = only(service.validator.validate_payload(msgs(service, [col("root", "a"), col("a", "b"), col("b", "a")])), "circular_reference")
    assert len(e) == 1 and "a -> b -> a" in e[0].message


# ---- ids -----------------------------------------------------------------------------
def test_duplicate_ids_in_one_message(service):
    e = only(service.validator.validate_payload(msgs(service, [text("root"), text("root")])), "duplicate_id")[0]
    assert e.component_id == "root" and e.path.endswith("/components/1/id")


def test_redefining_an_id_in_a_later_message_is_an_update_not_an_error(service):
    m = msgs(service, [text("root", "old")]) + [{"version": "1.0", "updateComponents": {"surfaceId": "s", "components": [text("root", "new")]}}]
    assert service.validator.validate_payload(m).valid


@pytest.mark.parametrize("bad", ["kpi-card", "1abc", "a b", ""])
def test_invalid_component_ids(service, bad):
    res = service.validator.validate_component({"id": bad, "component": "Text", "text": "x"})
    assert not res.valid
    assert any(e.code in ("invalid_component_id", "invalid_value", "type_mismatch") for e in res.errors)


def test_invalid_component_id_is_specific(service):
    e = only(service.validator.validate_component({"id": "kpi-card", "component": "Text", "text": "x"}), "invalid_component_id")[0]
    assert e.component_id == "kpi-card" and "UAX #31" in e.message and e.path == "/id"


# ---- data binding paths / data model ---------------------------------------------------
@pytest.mark.parametrize("bad", ["a~b", "/a~2", "~"])
def test_invalid_data_binding_path(service, bad):
    e = only(service.validator.validate_component({"id": "t", "component": "Text", "text": {"@path": bad}}), "invalid_data_binding_path")[0]
    assert e.component_id == "t" and e.path == "/text/@path" and bad in e.message


def test_every_bad_binding_reported(service):
    res = service.validator.validate_component({"id": "k", "component": "KpiCard", "label": {"@path": "a~"}, "value": {"@path": "b~"}})
    assert [e.path for e in only(res, "invalid_data_binding_path")] == ["/label/@path", "/value/@path"]


def test_invalid_template_path(service):
    comp = {"id": "root", "component": "List", "children": {"componentId": "r", "path": "items~"}}
    assert "invalid_data_binding_path" in codes(service.validator.validate_payload(msgs(service, [comp, text("r")])))


def test_invalid_data_model_path(service):
    m = msgs(service, [text("root")]) + [{"version": "1.0", "updateDataModel": {"surfaceId": "s", "path": "a b~", "value": 1}}]
    e = only(service.validator.validate_payload(m), "invalid_data_model_path")[0]
    assert e.surface_id == "s" and e.path == "/2/updateDataModel/path"


def test_data_model_value_required(service):
    m = msgs(service, [text("root")]) + [{"version": "1.0", "updateDataModel": {"surfaceId": "s", "path": "/a"}}]
    e = only(service.validator.validate_payload(m), "invalid_message")[0]
    assert "value" in e.message and e.path == "/2/updateDataModel"


def test_data_model_null_value_is_valid_delete(service):
    m = msgs(service, [text("root")]) + [{"version": "1.0", "updateDataModel": {"surfaceId": "s", "path": "/a", "value": None}}]
    assert service.validator.validate_payload(m).valid


def test_initial_data_model_must_be_object(service):
    m = [{"version": "1.0", "createSurface": {"surfaceId": "s", "catalogId": service.document["catalogId"], "dataModel": 5}}]
    assert "invalid_message" in codes(service.validator.validate_payload(m))


# ---- functions and actions -----------------------------------------------------------
def test_unknown_function(service):
    comp = {"id": "root", "component": "Text", "text": {"@call": "nope", "args": {}}}
    e = only(service.validator.validate_payload(msgs(service, [comp])), "unrecognized_function")[0]
    assert e.component_id == "root" and e.path.endswith("/components/0/text") and "formatString" in e.message


def test_function_argument_errors(service):
    comp = {"id": "root", "component": "Text", "text": {"@call": "formatString", "args": {"zzz": 1}}}
    res = service.validator.validate_payload(msgs(service, [comp]))
    assert {"missing_required_property", "unsupported_property"} <= set(codes(res))


def test_unknown_function_in_action(service):
    comp = {"id": "root", "component": "Button", "child": "t", "action": {"functionCall": {"@call": "nope"}}}
    res = service.validator.validate_payload(msgs(service, [comp, text("t")]))
    assert only(res, "unrecognized_function")[0].path.endswith("/action/functionCall")


@pytest.mark.parametrize("action,fragment", [({}, "'event'"), ({"event": {}}, "name"), ({"event": {"name": ""}}, "name"),
                                              ({"event": {"name": "x"}, "functionCall": {"@call": "openUrl"}}, "not both"), ("go", "object")])
def test_invalid_action(service, action, fragment):
    comp = {"id": "root", "component": "Button", "child": "t", "action": action}
    e = only(service.validator.validate_payload(msgs(service, [comp, text("t")])), "invalid_action")[0]
    assert fragment in e.message and e.component_id == "root"


# ---- lifecycle ----------------------------------------------------------------------
def test_update_before_create(service):
    e = only(service.validator.validate_payload(msgs(service, [text("root")], create=False)), "unknown_surface")[0]
    assert e.surface_id == "s" and "createSurface" in e.message


def test_duplicate_create_surface(service):
    m = msgs(service, [text("root")])
    m.insert(1, m[0])
    assert "duplicate_surface" in codes(service.validator.validate_payload(m))


def test_update_after_delete(service):
    m = msgs(service, [text("root")]) + [{"version": "1.0", "deleteSurface": {"surfaceId": "s"}}, {"version": "1.0", "updateComponents": {"surfaceId": "s", "components": [text("root")]}}]
    assert "unknown_surface" in codes(service.validator.validate_payload(m))


def test_delete_unknown_surface(service):
    assert "unknown_surface" in codes(service.validator.validate_payload({"version": "1.0", "deleteSurface": {"surfaceId": "nope"}}))


# ---- partial mode ---------------------------------------------------------------------
def test_partial_skips_whole_surface_rules(service):
    frag = {"version": "1.0", "updateComponents": {"surfaceId": "s", "components": [col("a", "elsewhere"), text("b")]}}
    assert not service.validator.validate_payload(frag).valid
    assert service.validator.validate_payload(frag, partial=True).valid


def test_partial_still_checks_components_ids_paths_functions(service):
    frag = {"version": "1.0", "updateComponents": {"surfaceId": "s", "components": [
        {"id": "a-b", "component": "Text", "text": {"@path": "x~"}}, {"id": "c", "component": "Nope"}]}}
    assert {"invalid_component_id", "invalid_data_binding_path", "unknown_component"} <= set(codes(service.validator.validate_payload(frag, partial=True)))


# ---- multiple simultaneous errors --------------------------------------------------------
def test_multiple_simultaneous_errors(service):
    comps = [col("root", "ghost", "bad-id", "k"), {"id": "bad-id", "component": "Text", "text": {"@path": "x~"}},
             {"id": "k", "component": "KpiCard", "label": 5}, text("lonely"), {"id": "z", "component": "Nope"}]
    res = service.validator.validate_payload(msgs(service, comps))
    assert {"dangling_reference", "invalid_component_id", "invalid_data_binding_path", "missing_required_property",
            "type_mismatch", "orphan_component", "unknown_component"} <= set(codes(res))
    assert all(e.message and e.code for e in res.errors) and len(res.errors) >= 7


def test_every_error_is_structured(service):
    res = service.validator.validate_payload(msgs(service, [col("root", "ghost"), text("lonely")]))
    for e in res.errors:
        assert e.code and e.message and e.path is not None and e.surface_id == "s"


def test_custom_container_components_get_reference_validation(service):
    """A custom component declaring official ChildList/ComponentId refs is covered with no extra code."""
    from app.catalog.models import ComponentDefinition, ComponentKind, RendererInfo
    from app.catalog.schema_helpers import component_schema, ref

    service.registry.register(ComponentDefinition(
        name="Panel", description="d", kind=ComponentKind.CUSTOM, renderer=RendererInfo(renderer_id="custom.panel"),
        schema=component_schema("Panel", "d", {"children": ref("ChildList", "Panel contents"), "footer": ref("ComponentId", "Footer")}, required=["children"])))
    ok = service.validator.validate_payload(msgs(service, [{"id": "root", "component": "Panel", "children": ["a"], "footer": "f"}, text("a"), text("f")]))
    assert ok.valid
    bad = service.validator.validate_payload(msgs(service, [{"id": "root", "component": "Panel", "children": ["a", "ghost"], "footer": "gone"}, text("a")]))
    assert sorted(e.reference for e in only(bad, "dangling_reference")) == ["ghost", "gone"]


def test_sdk_backstop_error_mapping():
    """The backstop only fires for SDK-known problems the service does not check itself; verify its mapping."""
    from a2ui.core.exceptions import A2uiErrorDetail, A2uiIntegrityError, A2uiValidationError

    from app.catalog.surface import SurfaceChecker

    (a,) = SurfaceChecker._map_sdk_error(A2uiIntegrityError("Component 'x' is not reachable from 'root'", surface_id="s"))
    assert (a.code, a.component_id, a.surface_id) == ("sdk_integrity_error", "x", "s")
    exc = A2uiValidationError("bad", details=[A2uiErrorDetail(path="components.c1.text", code="invalid_value", message="m", surface_id="s")])
    (b,) = SurfaceChecker._map_sdk_error(exc)
    assert (b.code, b.component_id, b.surface_id, b.message) == ("sdk_invalid_value", "c1", "s", "m")


def test_sdk_backstop_runs_and_accepts_every_valid_surface_here(service):
    """No false positives: the backstop is exercised on valid payloads, including streamed and partial ones."""
    m = msgs(service, [col("root", "a"), text("a")])
    assert service.validator._surface.backstop(m, partial=False) == []
    frag = [{"version": "1.0", "updateComponents": {"surfaceId": "elsewhere", "components": [text("a")]}}]
    assert service.validator._surface.backstop(frag, partial=True) == []
