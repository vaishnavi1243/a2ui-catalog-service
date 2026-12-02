from app.catalog.models import ComponentDefinition, ComponentExample, ComponentKind, RendererInfo
from app.catalog.schema_helpers import component_schema, dynamic_string, dynamic_value

NAME = "RevenueChart"
DESCRIPTION = (
    "A time-series or categorical chart for revenue-like figures. Data is an array of "
    "{label, value} points, given inline or bound to the data model."
)

DEFINITION = ComponentDefinition(
    name=NAME,
    description=DESCRIPTION,
    schema=component_schema(
        NAME,
        DESCRIPTION,
        {
            "title": dynamic_string("Chart title."),
            "chartType": {"type": "string", "enum": ["line", "bar", "area"], "default": "line", "description": "Visual style."},
            "data": dynamic_value("Array of {label: string, value: number} points, or a {\"@path\": ...} binding to one."),
            "currency": {"type": "string", "pattern": "^[A-Z]{3}$", "description": "ISO 4217 code used to format values, e.g. 'USD'."},
        },
        required=["data"],
    ),
    category="charts",
    tags=["chart", "revenue", "timeseries", "dashboard"],
    version="1.0.0",
    kind=ComponentKind.CUSTOM,
    renderer=RendererInfo(renderer_id="custom.revenue-chart", frameworks=[], min_renderer_version=None),
    examples=[
        ComponentExample(
            title="Inline data",
            component={
                "id": "revChart", "component": "RevenueChart", "title": "Revenue by quarter", "chartType": "bar", "currency": "USD",
                "data": [{"label": "Q1", "value": 120}, {"label": "Q2", "value": 150}],
            },
        ),
        ComponentExample(
            title="Data-bound",
            component={"id": "revChart2", "component": "RevenueChart", "data": {"@path": "/revenue/monthly"}},
        ),
    ],
)
