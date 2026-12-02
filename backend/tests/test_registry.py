import pytest

from app.catalog.models import ComponentDefinition, ComponentKind, RendererInfo
from app.catalog.registry import ComponentRegistry, DuplicateComponentError, UnknownComponentError
from app.catalog.schema_helpers import component_schema, dynamic_string

STANDARD = {"Text", "Image", "Icon", "Video", "AudioPlayer", "Row", "Column", "List", "Card", "Tabs",
            "Modal", "Divider", "Button", "TextField", "CheckBox", "ChoicePicker", "Slider", "DateTimeInput"}


def make(name="Badge", kind=ComponentKind.CUSTOM, **kw):
    return ComponentDefinition(
        name=name, description="A badge.", kind=kind, renderer=RendererInfo(renderer_id="custom.badge"),
        schema=component_schema(name, "A badge.", {"text": dynamic_string("Badge text")}, required=["text"]), **kw,
    )


def test_standard_components_registered(service):
    std = {d.name for d in service.registry.list(kind=ComponentKind.STANDARD)}
    assert std == STANDARD
    assert all(d.kind == ComponentKind.STANDARD and d.renderer.renderer_id.startswith("a2ui.basic.") for d in service.registry.list(kind=ComponentKind.STANDARD))


def test_custom_components_discovered(service):
    assert {d.name for d in service.registry.list(kind=ComponentKind.CUSTOM)} >= {"KpiCard", "RevenueChart", "DataTable"}


def test_register_custom_component_without_touching_registry(service):
    before = service.registry.revision
    service.registry.register(make())
    assert "Badge" in service.registry and service.registry.revision == before + 1
    assert "Badge" in service.document["components"]  # catalog regenerated automatically


def test_duplicate_registration_rejected(service):
    with pytest.raises(DuplicateComponentError, match="KpiCard"):
        service.registry.register(make("KpiCard"))
    with pytest.raises(DuplicateComponentError, match="Text"):
        service.registry.register(make("Text"))


def test_unknown_get(service):
    with pytest.raises(UnknownComponentError):
        service.registry.get("Nope")


def test_definition_requires_matching_const():
    with pytest.raises(ValueError, match="component.const"):
        ComponentDefinition(name="Foo", description="x", kind=ComponentKind.CUSTOM, renderer=RendererInfo(renderer_id="x"),
                            schema=component_schema("Bar", "x", {}))


def test_required_optional_properties(service):
    kpi = service.registry.get("KpiCard")
    assert kpi.required_properties == ["label", "value"]
    assert {"delta", "trend"} <= set(kpi.optional_properties)
    btn = service.registry.get("Button")  # standard, composed via allOf
    assert {"child", "action"} <= set(btn.required_properties)


def test_filters(service):
    r = service.registry
    assert {d.name for d in r.list(category="charts")} == {"RevenueChart"}
    assert {d.name for d in r.list(tag="kpi")} == {"KpiCard"}
    assert {d.name for d in r.list(q="tabular")} == {"DataTable"}
