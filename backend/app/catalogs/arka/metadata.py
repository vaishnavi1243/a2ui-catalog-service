"""Application metadata for the ARKA analytics catalog.

Everything here is NON-PROTOCOL: it describes how ARKA uses each component (category, tags, examples, property
meaning, how ARKA's compiler binds a property, what the platform owns). It is read by the builder into the
`x-catalogService` extension and the instructions text only. It is never merged into a component's JSON Schema,
so it cannot loosen or tighten validation. The schemas themselves come, unmodified, from
`contract/a2ui-analytics-catalog.v1.json`.

Sources: the ARKA catalogue contract (property names, types), ARKA's compiler rules (which properties are bound with
`@path` and which stay literal, and the platform-added ones) and the shapes ARKA's Analytics results use for the
bound arrays. See docs/arka-catalog.md.
"""

from __future__ import annotations

from app.catalog.models import ComponentExample, PropertyMeta

OWNER = "arka"
# Every component carries the version of the catalogue release its contract was taken from.
COMPONENT_VERSION = "1.5.0"
ARKA_FOLLOW_UP_EVENT = "ask_follow_up"  # the A2UI action event ARKA's FollowUpButton and bar drill send


def _data(description: str) -> PropertyMeta:
    return PropertyMeta(description=description, binding="data")


def _literal(description: str, *, platform_owned: bool = False) -> PropertyMeta:
    return PropertyMeta(description=description, binding="literal", platform_owned=platform_owned)


def _ex(title: str, component: dict, description: str = "") -> ComponentExample:
    return ComponentExample(title=title, description=description, component=component)


NUMBERS = (
    "Figures are exact decimal STRINGS produced by the owning analytics operation (for example \"1420.245\"). "
    "They are displayed, never recomputed, and never written as JSON numbers."
)

METADATA: dict[str, dict] = {
    "Column": {
        "description": "Vertical stack. A surface has one root Column (id `root`) whose `children` lists the component ids shown, in order.",
        "category": "layout", "tags": ["layout", "vertical", "root"],
        "properties": {"children": _literal("Ids of the child components, in display order (a static list of ids).")},
        "examples": [_ex("Root column", {"id": "root", "component": "Column", "children": ["headline", "kpi", "table"]})],
    },
    "Text": {
        "description": "A paragraph of text: a headline or an explanation.",
        "category": "display", "tags": ["text", "headline", "explanation"],
        "properties": {"text": _data("The text. Normally bound to the data model with {\"@path\": \"/<id>/text\"}.")},
        "examples": [_ex("Bound headline", {"id": "headline", "component": "Text", "text": {"@path": "/headline/text"}})],
    },
    "Notice": {
        "description": "A short coloured note about the state of the answer (unsupported, no data, incomplete, definition unavailable).",
        "category": "feedback", "tags": ["notice", "state", "alert"],
        "properties": {
            "tone": _literal("INFO, WARNING or ERROR. Always a literal, never bound."),
            "text": _data("The note's text. Normally bound with {\"@path\": \"/<id>/text\"}."),
        },
        "examples": [_ex("Warning notice", {"id": "state", "component": "Notice", "tone": "WARNING", "text": {"@path": "/state/text"}})],
    },
    "KpiCard": {
        "description": "A summary card: a title, a subtitle and a few highlighted facts, with an optional change indicator and follow-up buttons.",
        "category": "data-display", "tags": ["kpi", "summary", "card", "highlights"],
        "properties": {
            "title": _data("Card heading."),
            "subtitle": _data("Scope line, e.g. the period and unit."),
            "highlights": _data(f"Array of {{label, value}} facts, bound with {{\"@path\": \"/<id>/highlights\"}}. value is a string. {NUMBERS}"),
            "delta": _data("Optional {label, value, direction} change that Analytics already worked out; direction is UP, DOWN or FLAT. Never computed here."),
            "trend": _data("Optional array of {label, value} points shown as a small sparkline beside the figure; value an exact decimal string; ordered by time."),
            "actions": _literal("Ids of FollowUpButton components shown inside the card. The platform adds them after validation.", platform_owned=True),
        },
        "examples": [
            _ex("Bound KPI card", {"id": "kpi", "component": "KpiCard", "title": {"@path": "/kpi/title"},
                                   "subtitle": {"@path": "/kpi/subtitle"}, "highlights": {"@path": "/kpi/highlights"}}),
            _ex("KPI card with change and follow-ups", {
                "id": "kpi", "component": "KpiCard", "title": {"@path": "/kpi/title"}, "subtitle": {"@path": "/kpi/subtitle"},
                "highlights": {"@path": "/kpi/highlights"}, "delta": {"@path": "/kpi/delta"}, "actions": ["followup_1", "followup_2"]},
                "`actions` and the buttons it lists are added by the platform."),
        ],
    },
    "FollowUpButton": {
        "description": "A button that asks a follow-up question. Its click is one A2UI action event carrying only the follow-up's id.",
        "category": "input", "tags": ["button", "follow-up", "action"],
        "platform_owned": True,
        "properties": {
            "label": _literal("Button text."),
            "action": _literal("An agent-side event: {\"event\": {\"name\": \"" + ARKA_FOLLOW_UP_EVENT + "\", \"context\": {\"question\": <follow-up id>}}}, all literal."),
        },
        "examples": [_ex("Follow-up button", {
            "id": "followup_1", "component": "FollowUpButton", "label": "By month",
            "action": {"event": {"name": ARKA_FOLLOW_UP_EVENT, "context": {"question": "revenue_by_month"}}}})],
    },
    "DataTable": {
        "description": "A table of exact values with a caption, column definitions and rows.",
        "category": "data-display", "tags": ["table", "rows", "columns"],
        "properties": {
            "caption": _data("Table caption."),
            "columns": _data("Array of {key, label, align}; align is left, center or right. Bound with {\"@path\": \"/<id>/columns\"}."),
            "rows": _data(f"Array of objects keyed by each column's `key`; every cell is a string. {NUMBERS}"),
        },
        "examples": [_ex("Bound table", {"id": "table", "component": "DataTable", "caption": {"@path": "/table/caption"},
                                         "columns": {"@path": "/table/columns"}, "rows": {"@path": "/table/rows"}})],
    },
    "BarChart": {
        "description": "Bars that compare categories on one measure.",
        "category": "charts", "tags": ["chart", "bar", "comparison"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. INR million."),
            "bars": _data(f"Array of {{label, value, drill?}} in draw order; `drill` is an optional id sent when the bar is clicked. {NUMBERS}"),
            "orientation": _literal("VERTICAL (default) or HORIZONTAL."),
            "drillEvent": _literal("Name of the A2UI event sent when a bar with a `drill` id is clicked. Added by the platform.", platform_owned=True),
            "drillHint": _literal("One line telling the reader the bars can be clicked. Added by the platform.", platform_owned=True),
        },
        "examples": [_ex("Bound bar chart", {"id": "chart", "component": "BarChart", "title": {"@path": "/chart/title"},
                                             "unit": {"@path": "/chart/unit"}, "bars": {"@path": "/chart/bars"}, "orientation": "HORIZONTAL"})],
    },
    "LineChart": {
        "description": "Lines over time, one per series, with an optional reference line.",
        "category": "charts", "tags": ["chart", "line", "time-series"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values."),
            "categories": _data("Array of period labels (the horizontal axis)."),
            "series": _data(f"Array of {{name, points}}; points are strings, one per category. {NUMBERS}"),
            "target": _data("Optional {label, value} reference line; value is an exact decimal string."),
            "drills": _data("Optional array with one entry per category: the id sent when that point is clicked, or null for a point that opens nothing. Same length as `categories`."),
            "drillEvent": _literal("Name of the A2UI event sent when a point with a drill id is clicked. Added by the platform.", platform_owned=True),
            "drillHint": _literal("One line telling the reader the points can be clicked. Added by the platform.", platform_owned=True),
        },
        "examples": [_ex("Bound line chart", {"id": "trend", "component": "LineChart", "title": {"@path": "/trend/title"},
                                              "unit": {"@path": "/trend/unit"}, "categories": {"@path": "/trend/categories"},
                                              "series": {"@path": "/trend/series"}})],
    },
    "DonutChart": {
        "description": "A ring that shows how one whole divides into parts (composition or share).",
        "category": "charts", "tags": ["chart", "donut", "composition", "share"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. INR million."),
            "slices": _data(f"Array of {{label, value}} in draw order; the slices are parts of one whole. {NUMBERS}"),
        },
        "examples": [_ex("Bound donut chart", {"id": "chart", "component": "DonutChart", "title": {"@path": "/chart/title"},
                                               "unit": {"@path": "/chart/unit"}, "slices": {"@path": "/chart/slices"}})],
    },
    "WaterfallChart": {
        "description": "A bridge from an opening level to a closing level through signed steps (a variance walk).",
        "category": "charts", "tags": ["chart", "waterfall", "bridge", "variance"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. INR million."),
            "steps": _data(f"Array of {{label, value, kind}} in order; kind is TOTAL (a bar from zero: opening or closing) or CHANGE "
                           f"(a signed step from the running level); value is signed for CHANGE. {NUMBERS}"),
        },
        "examples": [_ex("Bound waterfall chart", {"id": "chart", "component": "WaterfallChart", "title": {"@path": "/chart/title"},
                                                   "unit": {"@path": "/chart/unit"}, "steps": {"@path": "/chart/steps"}})],
    },
    "TreemapChart": {
        "description": "Nested rectangles sized by value, to show composition across many categories and an optional grouping.",
        "category": "charts", "tags": ["chart", "treemap", "composition", "hierarchy"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. INR million."),
            "nodes": _data(f"Array of {{label, value, group?}}; `group` is an optional parent label. {NUMBERS}"),
        },
        "examples": [_ex("Bound treemap chart", {"id": "chart", "component": "TreemapChart", "title": {"@path": "/chart/title"},
                                                 "unit": {"@path": "/chart/unit"}, "nodes": {"@path": "/chart/nodes"}})],
    },
    "VegaLiteChart": {
        "description": "An analytical chart drawn by Vega-Lite from a closed description: a mark, the encoded fields and the data rows. "
                       "It is NOT a Vega-Lite document: ARKA builds the specification itself, so there is no URL, transform, expression or script. "
                       "Marks: `rect` is a heatmap (x and y categories, color quantitative), `point` a scatter (x and y quantitative), "
                       "`area` a filled trend, and `bar` and `line` as usual.",
        "category": "charts", "tags": ["chart", "vega-lite", "analytical", "heatmap", "scatter", "area"],
        "properties": {
            "title": _data("Chart title."),
            "description": _data("Optional one-sentence description for assistive technology."),
            "unit": _data("Unit of the plotted quantity, e.g. INR million."),
            "mark": _literal("bar, line, area, point (scatter) or rect (heatmap). Always a literal."),
            "encoding": _literal("{x, y, color?}; each is {field, type, title?}. `field` names a key of the data rows (a plain identifier); "
                                 "`type` is nominal, ordinal, quantitative or temporal. A quantitative field must hold exact decimal strings."),
            "data": _data(f"Array of row objects keyed by field name; every cell is a string. {NUMBERS}"),
        },
        "examples": [_ex("Revenue by business unit", {
            "id": "vl", "component": "VegaLiteChart", "title": {"@path": "/vl/title"}, "unit": {"@path": "/vl/unit"},
            "mark": "bar", "encoding": {"x": {"field": "businessUnit", "type": "nominal", "title": "Business unit"},
                                        "y": {"field": "revenue", "type": "quantitative", "title": "Revenue"}},
            "data": {"@path": "/vl/data"}})],
    },
    "FlourishChart": {
        "description": "A published Flourish visualization embedded by its id (specialised or storytelling charts such as a Sankey). "
                       "ARKA draws only visualizations published under its own Flourish account; the data lives in the published visualization.",
        "category": "charts", "tags": ["chart", "flourish", "sankey", "storytelling", "embed"],
        "properties": {
            "title": _data("Chart title, also the embed's accessible name."),
            "description": _data("Optional one-sentence description for assistive technology."),
            "visualizationId": _literal("The numeric id of a PUBLISHED Flourish visualization (digits only). Never a URL."),
            "template": _literal("The kind of visualization published: sankey. Always a literal."),
        },
        "examples": [_ex("A published Sankey", {
            "id": "flow", "component": "FlourishChart", "title": {"@path": "/flow/title"},
            "visualizationId": "1234567", "template": "sankey"},
            "The id here only illustrates the shape: use the id of a visualization that is actually published.")],
    },
}

INSTRUCTIONS_PREAMBLE = """\
ARKA analytics catalog (A2UI v1.0). This catalog has no functions and no official Basic Catalog components.

1. Use only the components listed below, with exactly the listed properties. Any other property is rejected.
2. Component data (texts, tables, series) lives in the surface's data model. Bind a property with {"@path": "/<componentId>/<property>"}; do not inline figures.
3. Financial and analytical figures are exact decimal STRINGS from the owning analytics operation. Never write them as numbers, never round them and never compute them.
4. Platform-owned components and properties (FollowUpButton, KpiCard.actions, BarChart.drillEvent, BarChart.drillHint, LineChart.drillEvent, LineChart.drillHint) are added by the platform after validation. Do not create or set them.
5. A surface has one root Column with id `root`; every other component is reachable from it."""
