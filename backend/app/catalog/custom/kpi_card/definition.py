from app.catalog.models import ComponentDefinition, ComponentExample, ComponentKind, RendererInfo
from app.catalog.schema_helpers import component_schema, dynamic_number, dynamic_string

NAME = "KpiCard"
DESCRIPTION = (
    "A compact card showing one key performance indicator: a label, a headline value, "
    "and an optional change indicator versus a previous period."
)

DEFINITION = ComponentDefinition(
    name=NAME,
    description=DESCRIPTION,
    schema=component_schema(
        NAME,
        DESCRIPTION,
        {
            "label": dynamic_string("Metric name, e.g. 'Monthly Revenue'."),
            "value": dynamic_string("Pre-formatted headline value, e.g. '$1.2M'."),
            "delta": dynamic_number("Optional change versus the previous period, as a percentage (e.g. 4.2 or -1.5)."),
            "trend": {
                "type": "string",
                "enum": ["up", "down", "flat"],
                "description": "Direction hint used to colour the delta.",
            },
        },
        required=["label", "value"],
    ),
    category="data-display",
    tags=["kpi", "metric", "dashboard", "card"],
    version="1.0.0",
    kind=ComponentKind.CUSTOM,
    renderer=RendererInfo(renderer_id="custom.kpi-card", frameworks=[], min_renderer_version=None),
    examples=[
        ComponentExample(
            title="Static KPI",
            component={"id": "kpiRevenue", "component": "KpiCard", "label": "Monthly Revenue", "value": "$1.2M", "delta": 4.2, "trend": "up"},
        ),
        ComponentExample(
            title="Data-bound KPI",
            description="Values read from the surface data model via path bindings.",
            component={"id": "kpiUsers", "component": "KpiCard", "label": {"@path": "/kpi/users/label"}, "value": {"@path": "/kpi/users/value"}},
        ),
    ],
)
