"""The ARKA catalog served by the service: exact contract, real ARKA message sets, strict validation."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest
from a2ui.core import STRICT_VALIDATION, Catalog, MessageProcessor, MessageProcessorOptions

from app.catalogs import arka

FIXTURES = Path(__file__).parent / "fixtures" / "arka"
ARKA = "/api/v1/catalogs/arka"
ARKA_CATALOG_ID = "urn:arka:catalog:analytics:1.9.0"
COMPONENTS = ["Column", "Text", "Notice", "KpiCard", "FollowUpButton", "DataTable", "BarChart", "LineChart", "DonutChart", "WaterfallChart", "TreemapChart", "ScatterChart", "HeatmapChart", "StackedBarChart", "GaugeChart", "VegaLiteChart", "FlourishChart", "StoryDeck", "StoryStep", "BulletChart", "RadarChart", "PictogramChart", "BubbleChart", "SankeyChart", "BumpChart", "SunburstChart", "BarRaceChart", "YouDrawItChart", "PackedBubbleChart"]


def message_sets() -> list[tuple[str, str, list]]:
    out = []
    for path in sorted(FIXTURES.glob("a2ui-v1-*.json")):
        for key, messages in json.loads(path.read_text()).items():
            if not key.startswith("$"):
                out.append((path.stem, key, messages))
    return out


SETS = message_sets()
CONTRACT = json.loads(arka.CONTRACT_PATH.read_text())


# ---- the ten components, exactly ------------------------------------------------------------
def test_all_29_components_exist_in_the_arka_catalog(hclient):
    body = hclient.get(f"{ARKA}/components").json()
    assert [c["name"] for c in body["components"]] == COMPONENTS and body["total"] == 29
    assert body["catalog"] == {"slug": "arka", "catalog_id": ARKA_CATALOG_ID, "version": "1.9.0"}
    assert set(hclient.get(ARKA).json()["components"]) == set(COMPONENTS)


def test_no_standard_components_and_no_revenue_chart_substitute(hclient):
    names = {c["name"] for c in hclient.get(f"{ARKA}/components").json()["components"]}
    assert "RevenueChart" not in names and "Row" not in names and "Button" not in names
    assert hclient.get(f"{ARKA}/components/RevenueChart").status_code == 404


def test_served_protocol_parts_equal_arkas_contract_exactly(hclient):
    served = hclient.get(ARKA).json()
    for key in ("protocolVersion", "catalogId", "components", "$defs"):
        assert served[key] == CONTRACT[key], key
    assert "functions" not in served and CONTRACT.get("functions") is None


@pytest.mark.parametrize("name", COMPONENTS)
def test_component_schema_is_arkas_unmodified(hclient, name):
    detail = hclient.get(f"{ARKA}/components/{name}").json()
    assert detail["schema"] == CONTRACT["components"][name]
    assert detail["schema"].get("unevaluatedProperties") is False  # ARKA's own closure is preserved


def test_metadata_never_changes_a_schema(hclient):
    served = hclient.get(ARKA).json()
    assert "x-catalogService" in served and "platformOwned" in served["x-catalogService"]["components"]["FollowUpButton"]
    for name, schema in served["components"].items():
        assert "platform_owned" not in json.dumps(schema) and "binding" not in json.dumps(schema)


def test_served_document_loads_in_the_official_python_sdk(hclient):
    catalog = Catalog.from_json(hclient.get(ARKA).json(), protocol_version="1.0")
    assert catalog.id == ARKA_CATALOG_ID and sorted(catalog.components) == sorted(COMPONENTS)


# ---- every ARKA message set, unchanged ---------------------------------------------------------
def test_the_fixture_files_are_present_and_not_trivial():
    assert len(SETS) >= 10
    assert {"answered", "unsupported", "no_data", "incomplete", "definition_unavailable", "total", "monthly"} <= {k for _, k, _ in SETS}


@pytest.mark.parametrize(("file", "key", "messages"), SETS, ids=[f"{f}:{k}" for f, k, _ in SETS])
def test_every_arka_message_set_validates_through_the_api(hclient, file, key, messages):
    assert messages[0]["createSurface"]["catalogId"] == ARKA_CATALOG_ID  # sent exactly as ARKA produced it
    result = hclient.post(f"{ARKA}/validate", json={"payload": messages}).json()
    assert result == {**result, "valid": True, "errors": []} and result["checked_components"] > 0
    assert result["catalog"]["catalog_id"] == ARKA_CATALOG_ID


@pytest.mark.parametrize(("file", "key", "messages"), SETS, ids=[f"{f}:{k}" for f, k, _ in SETS])
def test_every_arka_message_set_also_passes_the_official_sdk_on_the_served_document(hclient, file, key, messages):
    """Independent of the service's own validator: the official SDK's strict MessageProcessor, loaded from the
    document the API serves (the same catalog document ARKA's runtime loads)."""
    catalog = Catalog.from_json(hclient.get(ARKA).json(), protocol_version="1.0")
    processor = MessageProcessor([catalog], options=MessageProcessorOptions(validation_config=STRICT_VALIDATION))
    processor.process_messages(copy.deepcopy(messages))
    for surface in processor.model.surfaces.values():
        surface.components_model.validate_topology(STRICT_VALIDATION)


def test_every_component_type_is_exercised_by_the_message_sets():
    used = {c["component"] for _, _, m in SETS for msg in m for c in msg["createSurface"]["components"]}
    assert used == set(COMPONENTS)


def test_arkas_surfaces_are_refused_by_the_generic_catalog(hclient):
    messages = next(m for _, k, m in SETS if k == "answered")
    result = hclient.post("/api/v1/catalogs/default/validate", json={"payload": messages}).json()
    assert result["valid"] is False and {e["code"] for e in result["errors"]} >= {"catalog_mismatch"}


# ---- strictness --------------------------------------------------------------------------------
MINIMAL = {
    "Column": {"children": ["a"]},
    "Text": {"text": "hello"},
    "Notice": {"tone": "INFO", "text": "note"},
    "KpiCard": {"title": "t", "subtitle": "s", "highlights": []},
    "FollowUpButton": {"label": "go", "action": {"event": {"name": "ask_follow_up"}}},
    "DataTable": {"caption": "c", "columns": [], "rows": []},
    "BarChart": {"title": "t", "unit": "u", "bars": []},
    "DonutChart": {"title": "t", "unit": "u", "slices": []},
    "WaterfallChart": {"title": "t", "unit": "u", "steps": []},
    "TreemapChart": {"title": "t", "unit": "u", "nodes": []},
    "ScatterChart": {"title": "t", "unit": "u", "points": []},
    "HeatmapChart": {"title": "t", "unit": "u", "cells": []},
    "StackedBarChart": {"title": "t", "unit": "u", "categories": [], "series": []},
    "GaugeChart": {"title": "t", "unit": "u", "value": "1", "max": "2"},
    "StoryDeck": {"title": "t", "steps": ["a"]},
    "StoryStep": {"headline": "h", "caption": "c", "children": ["a"]},
    "BulletChart": {"title": "t", "unit": "u", "rows": []},
    "RadarChart": {"title": "t", "unit": "u", "axes": [], "profiles": []},
    "PictogramChart": {"title": "t", "unit": "u", "perIcon": "100", "rows": []},
    "BubbleChart": {"title": "t", "unit": "u", "xLabel": "x", "yLabel": "y", "sizeLabel": "s", "points": []},
    "SankeyChart": {"title": "t", "unit": "u", "nodes": [], "links": []},
    "BumpChart": {"title": "t", "categories": [], "series": []},
    "SunburstChart": {"title": "t", "unit": "u", "nodes": []},
    "BarRaceChart": {"title": "t", "unit": "u", "frames": []},
    "PackedBubbleChart": {"title": "t", "unit": "u", "layout": "packed", "sizeLabel": "s", "groupLabel": "g", "valueLabel": "v", "points": []},
    "YouDrawItChart": {"title": "t", "unit": "u", "seriesName": "n", "categories": [], "points": [], "revealFrom": 1},
    "LineChart": {"title": "t", "unit": "u", "categories": [], "series": []},
    "VegaLiteChart": {
        "title": "t", "unit": "u", "mark": "bar", "data": [],
        "encoding": {"x": {"field": "a", "type": "nominal"}, "y": {"field": "b", "type": "quantitative"}},
    },
    "FlourishChart": {"title": "t", "visualizationId": "1234567", "template": "sankey"},
}


@pytest.mark.parametrize("name", COMPONENTS)
def test_the_minimal_form_of_each_component_is_valid(hclient, name):
    result = hclient.post(f"{ARKA}/validate", json={"component": {"id": "x", "component": name, **MINIMAL[name]}}).json()
    assert result["valid"] is True, result["errors"]


@pytest.mark.parametrize("name", COMPONENTS)
def test_unsupported_properties_are_rejected(hclient, name):
    result = hclient.post(f"{ARKA}/validate", json={"component": {"id": "x", "component": name, **MINIMAL[name], "color": "red"}}).json()
    assert result["valid"] is False
    assert [(e["code"], e["path"]) for e in result["errors"]] == [("unsupported_property", "/color")]


@pytest.mark.parametrize("extra", ["weight", "accessibility", "metadata"])
def test_properties_arka_does_not_list_are_rejected_even_if_the_protocol_has_them_elsewhere(hclient, extra):
    comp = {"id": "x", "component": "Text", "text": "hi", extra: {}}
    assert hclient.post(f"{ARKA}/validate", json={"component": comp}).json()["valid"] is False


def test_unsupported_properties_are_rejected_inside_a_complete_message(hclient):
    messages = copy.deepcopy(next(m for _, k, m in SETS if k == "answered"))
    messages[0]["createSurface"]["components"][1]["text"] = {"@path": "/headline/text"}
    messages[0]["createSurface"]["components"][1]["variant"] = "caption"  # a generic Text property, not ARKA's
    result = hclient.post(f"{ARKA}/validate", json={"payload": messages}).json()
    assert result["valid"] is False and result["errors"][0]["code"] == "unsupported_property"


@pytest.mark.parametrize("name", COMPONENTS)
def test_each_required_property_is_enforced(hclient, name):
    for prop in MINIMAL[name]:
        comp = {"id": "x", "component": name, **{k: v for k, v in MINIMAL[name].items() if k != prop}}
        errors = hclient.post(f"{ARKA}/validate", json={"component": comp}).json()["errors"]
        assert [(e["code"], e["path"]) for e in errors] == [("missing_required_property", f"/{prop}")], (name, prop)


def test_optional_properties_are_accepted(hclient):
    cases = {
        "KpiCard": {"delta": {"@path": "/kpi/delta"}, "trend": {"@path": "/kpi/trend"}, "actions": ["followup_1"]},
        "BarChart": {"orientation": "HORIZONTAL", "drillEvent": "ask_follow_up", "drillHint": "Click a bar."},
        "LineChart": {"target": {"@path": "/trend/target"}},
        "ScatterChart": {"xLabel": "Revenue", "yLabel": "Margin"},
        "StackedBarChart": {"orientation": "HORIZONTAL"},
        "GaugeChart": {"min": "0", "target": {"@path": "/g/target"}},
        "StoryDeck": {"mode": "SCROLL"},
        "StoryStep": {"notes": {"@path": "/s/notes"}},
    }
    for name, extra in cases.items():
        comp = {"id": "x", "component": name, **MINIMAL[name], **extra}
        assert hclient.post(f"{ARKA}/validate", json={"component": comp}).json()["valid"] is True, name


def test_enums_are_enforced(hclient):
    bad = [{"component": "Notice", "tone": "LOUD", "text": "x"}, {"component": "BarChart", "title": "t", "unit": "u", "bars": [], "orientation": "DIAGONAL"}]
    for comp in bad:
        result = hclient.post(f"{ARKA}/validate", json={"component": {"id": "x", **comp}}).json()
        assert result["valid"] is False and result["errors"][0]["code"] == "invalid_enum_value"


def test_follow_up_action_must_be_a_real_action(hclient):
    comp = {"id": "x", "component": "FollowUpButton", "label": "go", "action": {"nope": 1}}
    assert hclient.post(f"{ARKA}/validate", json={"component": comp}).json()["errors"][0]["code"] == "invalid_action"


def test_a_surface_for_another_catalog_id_is_refused(hclient):
    messages = copy.deepcopy(next(m for _, k, m in SETS if k == "answered"))
    messages[0]["createSurface"]["catalogId"] = "urn:arka:catalog:analytics:1.0.0"
    assert "catalog_mismatch" in {e["code"] for e in hclient.post(f"{ARKA}/validate", json={"payload": messages}).json()["errors"]}


def test_unknown_components_are_refused_with_the_arka_list(hclient):
    result = hclient.post(f"{ARKA}/validate", json={"component": {"id": "x", "component": "RevenueChart", "data": []}}).json()
    assert result["errors"][0]["code"] == "unknown_component" and "LineChart" in result["errors"][0]["message"]


# ---- DataTable and @path bindings --------------------------------------------------------------
def _table_surface(**table):
    return [{"version": "1.0", "createSurface": {"surfaceId": "s", "catalogId": ARKA_CATALOG_ID, "components": [
        {"id": "root", "component": "Column", "children": ["table"]}, {"id": "table", "component": "DataTable", **table}],
        "dataModel": {"table": {"caption": "C", "columns": [{"key": "member", "label": "Unit", "align": "left"}], "rows": [{"member": "BU-01"}]}}}}]


def test_datatable_accepts_path_bindings_for_caption_columns_and_rows(hclient):
    messages = _table_surface(caption={"@path": "/table/caption"}, columns={"@path": "/table/columns"}, rows={"@path": "/table/rows"})
    assert hclient.post(f"{ARKA}/validate", json={"payload": messages}).json()["valid"] is True


def test_datatable_still_accepts_literal_values(hclient):
    messages = _table_surface(caption="Revenue", columns=[{"key": "m", "label": "M"}], rows=[{"m": "1420.245"}])
    assert hclient.post(f"{ARKA}/validate", json={"payload": messages}).json()["valid"] is True


def test_datatable_rejects_a_malformed_binding_path(hclient):
    messages = _table_surface(caption="C", columns={"@path": "/table/~columns"}, rows={"@path": "/table/rows"})
    result = hclient.post(f"{ARKA}/validate", json={"payload": messages}).json()
    assert "invalid_data_binding_path" in {e["code"] for e in result["errors"]}


def test_the_generic_datatable_does_not_have_this_binding_so_the_catalogs_really_differ(hclient):
    """Documents the difference: the generic DataTable takes a literal columns array only."""
    comp = {"id": "t", "component": "DataTable", "columns": {"@path": "/table/columns"}, "rows": {"@path": "/table/rows"}}
    assert hclient.post("/api/v1/catalogs/default/validate", json={"component": comp}).json()["valid"] is False
    arka_comp = {"id": "t", "component": "DataTable", "caption": "C", "columns": {"@path": "/table/columns"}, "rows": {"@path": "/table/rows"}}
    assert hclient.post(f"{ARKA}/validate", json={"component": arka_comp}).json()["valid"] is True


# ---- exact decimal strings ---------------------------------------------------------------------
def _figures(model: dict):
    """Every figure ARKA binds: bar values, cells, series points, highlight, delta and target values."""
    for block in model.values():
        for bar in block.get("bars", []):
            yield bar["value"]
        for row in block.get("rows", []):
            for key, value in row.items():
                if key == "icons":  # a whole number of icons (PictogramChart), not a figure
                    continue
                yield from (value if isinstance(value, list) else [value])  # BulletChart `ranges` is a list of figures
        for series in block.get("series", []):
            yield from series.get("points", [])  # BumpChart series carry whole-number ranks instead
        for fact in block.get("highlights", []):
            yield fact["value"]
        for key in ("delta", "target"):
            if key in block:
                yield block[key]["value"]


def test_every_figure_in_arkas_message_sets_is_an_exact_string():
    seen = 0
    for _, _, messages in SETS:
        for msg in messages:
            for figure in _figures(msg["createSurface"].get("dataModel", {})):
                assert isinstance(figure, str), figure
                seen += 1
    assert seen > 50


@pytest.mark.parametrize(("file", "key", "messages"), SETS, ids=[f"{f}:{k}" for f, k, _ in SETS])
def test_validation_never_alters_the_figures_it_is_given(hclient, file, key, messages):
    before = copy.deepcopy(messages)
    result = hclient.post(f"{ARKA}/validate", json={"payload": messages}).json()
    assert result["valid"] and messages == before
    # and what travels through JSON keeps the digits: "1420.245" stays that exact text, not 1420.245 or 1420.25
    assert json.loads(json.dumps(messages)) == before


def test_trailing_zeros_survive_because_figures_are_strings(hclient):
    messages = _table_surface(caption="C", columns=[{"key": "v", "label": "V"}], rows=[{"v": "1420.2450"}])
    sent = json.dumps(messages)
    assert hclient.post(f"{ARKA}/validate", json={"payload": messages}).json()["valid"] is True
    assert "1420.2450" in sent  # a JSON number would have lost the trailing zero


def test_instructions_and_property_metadata_state_the_decimal_string_convention(hclient):
    text = hclient.get(f"{ARKA}/instructions").text
    assert "exact decimal STRINGS" in text and "Never write them as numbers" in text
    for name in ("KpiCard", "DataTable", "BarChart", "LineChart"):
        meta = hclient.get(f"{ARKA}/components/{name}").json()["property_meta"]
        assert any("exact decimal STRINGS" in (m["description"] or "") for m in meta.values()), name


# ---- metadata: ownership, binding, descriptions, examples --------------------------------------
def test_platform_ownership_is_recorded(hclient):
    detail = {n: hclient.get(f"{ARKA}/components/{n}").json() for n in COMPONENTS}
    assert detail["FollowUpButton"]["platform_owned"] is True
    assert all(detail[n]["platform_owned"] is False for n in COMPONENTS if n != "FollowUpButton")
    flagged = {(n, p) for n, d in detail.items() for p, m in d["property_meta"].items() if m["platform_owned"]}
    assert flagged == {("KpiCard", "actions"), ("BarChart", "drillEvent"), ("BarChart", "drillHint"),
                       ("LineChart", "drillEvent"), ("LineChart", "drillHint")}
    assert all(d["owner"] == "arka" for d in detail.values())


def test_binding_behaviour_matches_arkas_compiler(hclient):
    def binding(component, prop):
        return hclient.get(f"{ARKA}/components/{component}").json()["property_meta"][prop]["binding"]

    for component, prop in [("Text", "text"), ("Notice", "text"), ("KpiCard", "highlights"), ("KpiCard", "delta"),
                            ("DataTable", "rows"), ("BarChart", "bars"), ("LineChart", "series"), ("LineChart", "target")]:
        assert binding(component, prop) == "data", (component, prop)
    for component, prop in [("Notice", "tone"), ("BarChart", "orientation"), ("FollowUpButton", "action"), ("Column", "children")]:
        assert binding(component, prop) == "literal", (component, prop)


def test_every_schema_property_has_a_description_and_every_component_an_example(hclient):
    for name in COMPONENTS:
        d = hclient.get(f"{ARKA}/components/{name}").json()
        assert set(d["property_meta"]) == set(d["properties"]), name
        assert all(m["description"] for m in d["property_meta"].values()), name
        assert d["examples"] and d["category"] and d["tags"] and d["version"] == "1.9.0", name
        assert d["renderer"]["renderer_id"] == f"arka.analytics.{name}"


@pytest.mark.parametrize("name", COMPONENTS)
def test_every_example_validates(hclient, name):
    for ex in hclient.get(f"{ARKA}/components/{name}").json()["examples"]:
        result = hclient.post(f"{ARKA}/validate", json={"component": ex["component"]}).json()
        assert result["valid"] is True, (ex["title"], result["errors"])


def test_arka_instructions_are_arkas_own(hclient):
    text = hclient.get(f"{ARKA}/instructions").text
    assert text.startswith("ARKA analytics catalog") and "FollowUpButton" in text and "Platform-owned" in text
    assert "use the Row and Column" not in text  # the generic catalog's guidance does not leak in


# ---- drift guard (runs only when pointed at ARKA's own file) -------------------------------------
@pytest.mark.skipif(not os.environ.get("ARKA_CATALOG_PATH"), reason="set ARKA_CATALOG_PATH to ARKA's a2ui-analytics-catalog.v1.json")
def test_the_vendored_contract_equals_arkas_current_file():
    """ARKA's file is a snapshot of what this service SERVES (see ARKA's catalogue lock), so it also carries the
    service-generated `x-catalogService` and `instructions`. The vendored input contract must agree with it on everything
    ARKA owns: the catalogue identity and every component schema."""
    theirs = json.loads(Path(os.environ["ARKA_CATALOG_PATH"]).read_text())
    if theirs["catalogId"] != CONTRACT["catalogId"]:
        pytest.skip(f"ARKA's file pins {theirs['catalogId']}; the vendored contract is {CONTRACT['catalogId']} (older pins are served from published versions)")
    for key in ("catalogId", "protocolVersion", "$id"):
        assert theirs.get(key) == CONTRACT.get(key), key
    assert theirs["components"] == CONTRACT["components"]


@pytest.mark.skipif(not os.environ.get("ARKA_CATALOG_PATH"), reason="set ARKA_CATALOG_PATH to ARKA's a2ui-analytics-catalog.v1.json")
def test_arkas_snapshot_is_exactly_what_the_service_serves(hclient):
    theirs = json.loads(Path(os.environ["ARKA_CATALOG_PATH"]).read_text())
    if theirs["catalogId"] != CONTRACT["catalogId"]:
        pytest.skip(f"ARKA's file pins {theirs['catalogId']}; the live catalogue is {CONTRACT['catalogId']} (older pins are served from published versions)")
    assert hclient.get(f"{ARKA}").json() == theirs


def test_a_contract_without_metadata_cannot_load(monkeypatch):
    broken = copy.deepcopy(CONTRACT)
    broken["components"]["Gauge"] = {"type": "object", "properties": {"component": {"const": "Gauge"}}, "required": ["component"]}
    monkeypatch.setattr(arka, "contract", lambda: broken)
    with pytest.raises(RuntimeError, match="must match"):
        arka.definitions()


# ---- the visualization-engine components refuse what could run code or fetch a remote resource ------
VEGA_OK = MINIMAL["VegaLiteChart"]


def _validate(hclient, name, props):
    return hclient.post(f"{ARKA}/validate", json={"component": {"id": "x", "component": name, **props}}).json()


@pytest.mark.parametrize(
    "props",
    [
        {**VEGA_OK, "mark": "text"},  # a mark outside the closed list
        {**VEGA_OK, "mark": "bar", "spec": {"data": {"url": "https://example.com/x.json"}}},  # no free spec
        {**VEGA_OK, "url": "https://example.com/x.json"},
        {**VEGA_OK, "encoding": {"x": {"field": "datum.a + 1", "type": "nominal"}, "y": VEGA_OK["encoding"]["y"]}},
        {**VEGA_OK, "encoding": {"x": {"field": "a", "type": "geo"}, "y": VEGA_OK["encoding"]["y"]}},
        {**VEGA_OK, "encoding": {"x": VEGA_OK["encoding"]["x"]}},  # y is required
        {**VEGA_OK, "encoding": {**VEGA_OK["encoding"], "tooltip": {"field": "a", "type": "nominal"}}},
    ],
)
def test_vega_lite_chart_refuses_an_unsafe_or_open_description(hclient, props):
    assert _validate(hclient, "VegaLiteChart", props)["valid"] is False


@pytest.mark.parametrize(
    "props",
    [
        {**MINIMAL["FlourishChart"], "visualizationId": "https://public.flourish.studio/visualisation/1/"},
        {**MINIMAL["FlourishChart"], "visualizationId": "12ab"},
        {**MINIMAL["FlourishChart"], "visualizationId": ""},
        {**MINIMAL["FlourishChart"], "template": "<script>"},
        {**MINIMAL["FlourishChart"], "src": "https://example.com"},
        {"title": "t", "template": "sankey"},  # an id is required
    ],
)
def test_flourish_chart_takes_only_a_numeric_id_and_a_known_template(hclient, props):
    assert _validate(hclient, "FlourishChart", props)["valid"] is False


def test_the_engine_components_accept_a_bound_title_and_data(hclient):
    bound = {**VEGA_OK, "title": {"@path": "/x/title"}, "data": {"@path": "/x/data"}}
    assert _validate(hclient, "VegaLiteChart", bound)["valid"] is True


# ---- 1.7.0: StoryDeck and StoryStep ------------------------------------------------------------------
STORY = json.loads((FIXTURES / "a2ui-v1-story-1-7.json").read_text())["story"]


def _story_with(edit) -> list:
    messages = copy.deepcopy(STORY)
    edit({c["id"]: c for c in messages[0]["createSurface"]["components"]})
    return messages


def _story_codes(hclient, messages) -> set:
    result = hclient.post(f"{ARKA}/validate", json={"payload": messages}).json()
    return {e["code"] for e in result["errors"]} if not result["valid"] else set()


def test_a_story_deck_of_steps_with_charts_validates(hclient):
    result = hclient.post(f"{ARKA}/validate", json={"payload": STORY}).json()
    assert result["valid"] is True and result["errors"] == [] and result["checked_components"] == 8


def test_story_components_are_closed_and_additions_only(hclient):
    for name, required in (("StoryDeck", {"component", "title", "steps"}), ("StoryStep", {"component", "headline", "caption", "children"})):
        schema = hclient.get(f"{ARKA}/components/{name}").json()["schema"]
        assert schema["unevaluatedProperties"] is False and set(schema["required"]) == required
    assert hclient.get(f"{ARKA}/components/StoryDeck").json()["schema"]["properties"]["mode"]["enum"] == ["CLICK", "SCROLL"]


def test_story_instructions_state_the_rules(hclient):
    text = hclient.get(f"{ARKA}/instructions").text
    for phrase in ("ordered sequence of insights", "owning analytics operation", "causal claim", "StoryStep may not contain another StoryDeck"):
        assert phrase in text, phrase


def test_a_story_deck_refuses_an_unknown_property(hclient):
    assert _story_codes(hclient, _story_with(lambda c: c["deck"].update(color="red")))


def test_a_story_deck_refuses_a_bad_mode(hclient):
    assert _story_codes(hclient, _story_with(lambda c: c["deck"].update(mode="AUTO")))


def test_a_story_step_without_children_is_refused(hclient):
    assert _story_codes(hclient, _story_with(lambda c: c["step1"].pop("children")))


def test_a_story_deck_with_a_dangling_step_is_refused(hclient):
    assert "dangling_reference" in _story_codes(hclient, _story_with(lambda c: c["deck"].update(steps=["step1", "missing"])))


# ---- 1.8.0: nine chart components ----------------------------------------------------------------------
NEW_CHARTS = {
    "BulletChart": {"component", "title", "unit", "rows"},
    "RadarChart": {"component", "title", "unit", "axes", "profiles"},
    "PictogramChart": {"component", "title", "unit", "perIcon", "rows"},
    "BubbleChart": {"component", "title", "unit", "xLabel", "yLabel", "sizeLabel", "points"},
    "SankeyChart": {"component", "title", "unit", "nodes", "links"},
    "BumpChart": {"component", "title", "categories", "series"},
    "SunburstChart": {"component", "title", "unit", "nodes"},
    "BarRaceChart": {"component", "title", "unit", "frames"},
    "YouDrawItChart": {"component", "title", "unit", "seriesName", "categories", "points", "revealFrom"},
}
CHARTS_18 = json.loads((FIXTURES / "a2ui-v1-charts-1-8.json").read_text())["charts"]


def test_the_nine_new_charts_are_closed_additions_with_the_listed_required_properties(hclient):
    for name, required in NEW_CHARTS.items():
        schema = hclient.get(f"{ARKA}/components/{name}").json()["schema"]
        assert schema["unevaluatedProperties"] is False and set(schema["required"]) == required, name
    assert "unit" not in CONTRACT["components"]["BumpChart"]["properties"]
    reveal = CONTRACT["components"]["YouDrawItChart"]["properties"]["revealFrom"]
    assert reveal == {"type": "integer", "minimum": 1}


def test_the_charts_surface_with_one_of_each_new_component_validates(hclient):
    result = hclient.post(f"{ARKA}/validate", json={"payload": CHARTS_18}).json()
    assert result["valid"] is True and result["errors"] == [] and result["checked_components"] == 10
    used = {c["component"] for c in CHARTS_18[0]["createSurface"]["components"]}
    assert used == set(NEW_CHARTS) | {"Column"}


def test_the_new_charts_bind_data_with_a_path_and_revealfrom_is_literal(hclient):
    for name in NEW_CHARTS:
        meta = hclient.get(f"{ARKA}/components/{name}").json()["property_meta"]
        for prop, m in meta.items():
            assert m["binding"] == ("literal" if (name, prop) == ("YouDrawItChart", "revealFrom") else "data"), (name, prop)


def test_chart_instructions_state_the_new_rule(hclient):
    text = hclient.get(f"{ARKA}/instructions").text
    for phrase in ("BumpChart or BarRaceChart", "SankeyChart", "causal claim", "invited to estimate"):
        assert phrase in text, phrase


BAD_NEW_CHART_PROPS = [
    (name, props, why)
    for name in NEW_CHARTS
    for props, why in (
        ({"color": "red"}, "unknown property"),
        ({"__drop__": sorted(NEW_CHARTS[name] - {"component"})[0]}, "missing required"),
    )
] + [
    ("YouDrawItChart", {"revealFrom": 0}, "below the minimum"),
    ("YouDrawItChart", {"revealFrom": "3"}, "a string, not an integer"),
    ("YouDrawItChart", {"revealFrom": 1.5}, "not a whole number"),
    ("YouDrawItChart", {"revealFrom": {"@path": "/g/revealFrom"}}, "bound, not literal"),
    ("BumpChart", {"unit": "u"}, "BumpChart has no unit"),
    ("BulletChart", {"title": 5}, "title must be a string"),
    ("BubbleChart", {"sizeLabel": 5}, "sizeLabel must be a string"),
    ("PictogramChart", {"perIcon": ["100"]}, "perIcon must be a string"),
    ("YouDrawItChart", {"seriesName": {"x": 1}}, "seriesName must be a string"),
]


@pytest.mark.parametrize(("name", "change", "why"), BAD_NEW_CHART_PROPS, ids=[f"{n}-{w}" for n, _, w in BAD_NEW_CHART_PROPS])
def test_a_new_chart_refuses_a_bad_property(hclient, name, change, why):
    props = {**MINIMAL[name]}
    for key, value in change.items():
        if key == "__drop__":
            props.pop(value)
        else:
            props[key] = value
    assert _validate(hclient, name, props)["valid"] is False, why


# ---- 1.9.0: PackedBubbleChart ----------------------------------------------------------------------------
PACKED_REQUIRED = {"component", "title", "unit", "layout", "sizeLabel", "groupLabel", "valueLabel", "points"}
CHARTS_19 = json.loads((FIXTURES / "a2ui-v1-charts-1-9.json").read_text())["packed"]


def test_packed_bubble_chart_is_a_closed_addition_with_the_listed_required_properties(hclient):
    schema = hclient.get(f"{ARKA}/components/PackedBubbleChart").json()["schema"]
    assert schema["unevaluatedProperties"] is False and set(schema["required"]) == PACKED_REQUIRED
    assert CONTRACT["components"]["PackedBubbleChart"]["properties"]["layout"] == {"type": "string", "enum": ["packed", "grouped", "beeswarm"]}


def test_the_packed_bubble_surface_validates(hclient):
    result = hclient.post(f"{ARKA}/validate", json={"payload": CHARTS_19}).json()
    assert result["valid"] is True and result["errors"] == [] and result["checked_components"] == 2
    assert {c["component"] for c in CHARTS_19[0]["createSurface"]["components"]} == {"Column", "PackedBubbleChart"}


def test_packed_bubble_chart_binds_data_with_a_path_and_layout_is_literal(hclient):
    detail = hclient.get(f"{ARKA}/components/PackedBubbleChart").json()
    assert detail["category"] == "charts" and detail["tags"] == ["chart", "bubble", "packed", "story"]
    for prop, m in detail["property_meta"].items():
        assert m["binding"] == ("literal" if prop == "layout" else "data"), prop
    assert "exact decimal" in detail["property_meta"]["points"]["description"]


def test_packed_bubble_instructions_mention_the_chart(hclient):
    text = hclient.get(f"{ARKA}/instructions").text
    assert "PackedBubbleChart" in text and "causal claim" in text


@pytest.mark.parametrize("layout", ["packed", "grouped", "beeswarm"])
def test_packed_bubble_chart_accepts_each_layout(hclient, layout):
    assert _validate(hclient, "PackedBubbleChart", {**MINIMAL["PackedBubbleChart"], "layout": layout})["valid"] is True


@pytest.mark.parametrize("layout", ["cluster", "PACKED", "", 3, {"@path": "/packed/layout"}])
def test_packed_bubble_chart_refuses_an_invalid_layout(hclient, layout):
    assert _validate(hclient, "PackedBubbleChart", {**MINIMAL["PackedBubbleChart"], "layout": layout})["valid"] is False


@pytest.mark.parametrize("missing", sorted(PACKED_REQUIRED - {"component"}))
def test_packed_bubble_chart_refuses_a_missing_property(hclient, missing):
    props = {k: v for k, v in MINIMAL["PackedBubbleChart"].items() if k != missing}
    assert _validate(hclient, "PackedBubbleChart", props)["valid"] is False


def test_packed_bubble_chart_refuses_an_unknown_property(hclient):
    assert _validate(hclient, "PackedBubbleChart", {**MINIMAL["PackedBubbleChart"], "color": "red"})["valid"] is False
