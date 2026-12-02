from app.catalog.models import ComponentDefinition, ComponentExample, ComponentKind, RendererInfo
from app.catalog.schema_helpers import component_schema, dynamic_string, dynamic_value

NAME = "DataTable"
DESCRIPTION = "A tabular view of records with typed, optionally sortable columns and optional pagination."

DEFINITION = ComponentDefinition(
    name=NAME,
    description=DESCRIPTION,
    schema=component_schema(
        NAME,
        DESCRIPTION,
        {
            "title": dynamic_string("Optional table title."),
            "columns": {
                "type": "array",
                "minItems": 1,
                "description": "Column definitions, in display order.",
                "items": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string", "description": "Field name in each row object."},
                        "header": dynamic_string("Column header text."),
                        "align": {"type": "string", "enum": ["left", "center", "right"], "default": "left"},
                        "sortable": {"type": "boolean", "default": False},
                    },
                    "required": ["key", "header"],
                    "additionalProperties": False,
                },
            },
            "rows": dynamic_value("Array of row objects keyed by column `key`, or a {\"@path\": ...} binding to one."),
            "pageSize": {"type": "integer", "minimum": 1, "description": "Rows per page. Omit to show all rows."},
        },
        required=["columns", "rows"],
    ),
    category="data-display",
    tags=["table", "grid", "records", "dashboard"],
    version="1.0.0",
    kind=ComponentKind.CUSTOM,
    renderer=RendererInfo(renderer_id="custom.data-table", frameworks=[], min_renderer_version=None),
    examples=[
        ComponentExample(
            title="Orders table",
            component={
                "id": "orders", "component": "DataTable", "title": "Recent orders", "pageSize": 10,
                "columns": [{"key": "id", "header": "Order"}, {"key": "total", "header": "Total", "align": "right", "sortable": True}],
                "rows": {"@path": "/orders"},
            },
        ),
    ],
)
