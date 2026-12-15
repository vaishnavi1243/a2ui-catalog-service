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
COMPONENT_VERSION = "1.9.0"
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
    "ScatterChart": {
        "description": "Points placed by two numeric measures, to show how they relate or to spot outliers (not a time series).",
        "category": "charts", "tags": ["chart", "scatter", "correlation", "outlier"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. INR million."),
            "xLabel": _data("Optional name of the horizontal measure."),
            "yLabel": _data("Optional name of the vertical measure."),
            "points": _data(f"Array of {{label?, x, y}}; `label` names the point when it is a member such as a business unit; x and y are strings. {NUMBERS}"),
        },
        "examples": [_ex("Bound scatter chart", {"id": "chart", "component": "ScatterChart", "title": {"@path": "/chart/title"},
                                                 "unit": {"@path": "/chart/unit"}, "points": {"@path": "/chart/points"}})],
    },
    "HeatmapChart": {
        "description": "A grid of two categories with one coloured cell per pair, to compare intensity across both at once (for example business unit by month).",
        "category": "charts", "tags": ["chart", "heatmap", "matrix", "intensity"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the cell values."),
            "cells": _data(f"Array of {{row, column, value}}; row and column are labels, value a string; a missing pair is an empty cell. {NUMBERS}"),
        },
        "examples": [_ex("Bound heatmap chart", {"id": "chart", "component": "HeatmapChart", "title": {"@path": "/chart/title"},
                                                 "unit": {"@path": "/chart/unit"}, "cells": {"@path": "/chart/cells"}})],
    },
    "StackedBarChart": {
        "description": "Bars split into stacked series, to show how each category's total divides into parts.",
        "category": "charts", "tags": ["chart", "stacked-bar", "composition", "part-to-whole"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values."),
            "categories": _data("Array of category labels, one bar each."),
            "series": _data(f"Array of {{name, points}}; one series per stack segment; points are strings, one per category. {NUMBERS}"),
            "orientation": _literal("VERTICAL (default) or HORIZONTAL."),
        },
        "examples": [_ex("Bound stacked bar chart", {"id": "chart", "component": "StackedBarChart", "title": {"@path": "/chart/title"},
                                                     "unit": {"@path": "/chart/unit"}, "categories": {"@path": "/chart/categories"},
                                                     "series": {"@path": "/chart/series"}})],
    },
    "GaugeChart": {
        "description": "One value shown against a range and an optional target, for attainment or utilisation.",
        "category": "charts", "tags": ["chart", "gauge", "attainment", "target"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the value, e.g. percent."),
            "value": _data(f"The measured value, a string. {NUMBERS}"),
            "min": _data("Optional lower end of the range, a string; zero when left out."),
            "max": _data("Upper end of the range, a string."),
            "target": _data("Optional {label, value} marker on the range; value is a string."),
        },
        "examples": [_ex("Bound gauge chart", {"id": "chart", "component": "GaugeChart", "title": {"@path": "/chart/title"},
                                               "unit": {"@path": "/chart/unit"}, "value": {"@path": "/chart/value"},
                                               "max": {"@path": "/chart/max"}})],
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
    "StoryDeck": {
        "description": "A guided story container: an ordered sequence of StoryStep components, each stating one insight with its own charts. "
                       "Use it only when the answer has an ordered sequence of insights.",
        "category": "story", "tags": ["story", "layout", "guided", "narrative", "steps"],
        "properties": {
            "title": _data("Title of the whole story."),
            "steps": _literal("Ids of the StoryStep components, in story order (a static list of ids)."),
            "mode": _literal("CLICK (previous/next paging, the default) or SCROLL (scroll-driven, with a sticky progress indicator). Always a literal."),
        },
        "examples": [_ex("A two-step story", {"id": "deck", "component": "StoryDeck", "title": {"@path": "/deck/title"},
                                               "steps": ["step1", "step2"], "mode": "CLICK"},
                         "Each step is a StoryStep whose children hold a BarChart; see StoryStep.")],
    },
    "StoryStep": {
        "description": "One stage of a StoryDeck: a headline, a caption that narrates the stage, the components shown in it and optional guided notes. "
                       "It may hold any component except a StoryDeck or another StoryStep.",
        "category": "story", "tags": ["story", "layout", "step", "caption", "annotation"],
        "properties": {
            "headline": _data("Short headline of the step."),
            "caption": _data("The narrative sentence shown with the step. It states only facts bound from the data model, never a claim the data does not establish."),
            "children": _literal("Ids of the charts, KpiCard, DataTable or Text components shown in this step, in order (a static list of ids). "
                                 "Never a StoryDeck or a StoryStep."),
            "notes": _data("Optional array of {label, text} guided annotations or insights tied to the step; both are strings."),
        },
        "examples": [_ex("A step with a bar chart", {"id": "step1", "component": "StoryStep", "headline": {"@path": "/step1/headline"},
                                                      "caption": {"@path": "/step1/caption"}, "children": ["chart1"],
                                                      "notes": {"@path": "/step1/notes"}})],
    },
    "BulletChart": {
        "description": "Bullet chart: for each row an actual value against a target, drawn over qualitative bands. Use it to compare performance with goals "
                       "across several measures or units. Not for a single value (use GaugeChart) or for a comparison without a target (use BarChart).",
        "category": "charts", "tags": ["chart", "bullet", "target", "performance"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. INR million."),
            "rows": _data(f"Array of {{label, actual, target, ranges}}; `ranges` is an array of strings, the upper bounds of the qualitative bands in ascending order. {NUMBERS}"),
        },
        "examples": [_ex("Bound bullet chart", {"id": "bullet", "component": "BulletChart", "title": {"@path": "/bullet/title"},
                                                "unit": {"@path": "/bullet/unit"}, "rows": {"@path": "/bullet/rows"}})],
    },
    "RadarChart": {
        "description": "Radar chart: one or more profiles compared across several axes. Use it for a profile over a small set of comparable measures. "
                       "Not for many axes or for axes with different units.",
        "category": "charts", "tags": ["chart", "radar", "profile", "comparison"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. percent."),
            "axes": _data("Array of {name, max}: the axes in draw order; `max` is the exact decimal string at the axis end."),
            "profiles": _data(f"Array of {{name, values}}; `values` is an array of strings aligned with `axes`. {NUMBERS}"),
        },
        "examples": [_ex("Bound radar chart", {"id": "radar", "component": "RadarChart", "title": {"@path": "/radar/title"},
                                               "unit": {"@path": "/radar/unit"}, "axes": {"@path": "/radar/axes"},
                                               "profiles": {"@path": "/radar/profiles"}})],
    },
    "PictogramChart": {
        "description": "Pictogram chart: each row is a count of icons, each icon standing for a fixed amount. Use it to make a small quantity easy to grasp. "
                       "Not for precise comparison (use BarChart or DataTable).",
        "category": "charts", "tags": ["chart", "pictogram", "icons", "count"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. INR million."),
            "perIcon": _data("How much one icon stands for, as text, e.g. \"100 INR million\"."),
            "rows": _data(f"Array of {{label, value, icons, partial}}; `icons` is a whole number of icons, `partial` a string fraction between 0 and 1 of the next icon. {NUMBERS}"),
        },
        "examples": [_ex("Bound pictogram chart", {"id": "picto", "component": "PictogramChart", "title": {"@path": "/picto/title"},
                                                   "unit": {"@path": "/picto/unit"}, "perIcon": {"@path": "/picto/perIcon"},
                                                   "rows": {"@path": "/picto/rows"}})],
    },
    "BubbleChart": {
        "description": "Bubble chart: points placed by two measures, sized by a third. Use it to compare items on three measures at once. "
                       "Not for two measures only (use ScatterChart); it shows association, never cause.",
        "category": "charts", "tags": ["chart", "bubble", "comparison", "three-measures"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. INR million / percent."),
            "xLabel": _data("Label of the horizontal measure."),
            "yLabel": _data("Label of the vertical measure."),
            "sizeLabel": _data("Label of the measure that sizes the bubble."),
            "points": _data(f"Array of {{label, x, y, size}}. {NUMBERS}"),
        },
        "examples": [_ex("Bound bubble chart", {"id": "bubble", "component": "BubbleChart", "title": {"@path": "/bubble/title"},
                                                "unit": {"@path": "/bubble/unit"}, "xLabel": {"@path": "/bubble/xLabel"},
                                                "yLabel": {"@path": "/bubble/yLabel"}, "sizeLabel": {"@path": "/bubble/sizeLabel"},
                                                "points": {"@path": "/bubble/points"}})],
    },
    "SankeyChart": {
        "description": "Sankey diagram: flows of a quantity between nodes, link width showing the amount. Use it when the answer is a flow from sources to destinations. "
                       "Not for a ranking over time or a plain breakdown (use TreemapChart or DonutChart).",
        "category": "charts", "tags": ["chart", "sankey", "flow"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. INR million."),
            "nodes": _data("Array of {id, label}: the nodes; `id` is what links refer to."),
            "links": _data(f"Array of {{source, target, value}}; `source` and `target` are node ids, `value` the flow. {NUMBERS}"),
        },
        "examples": [_ex("Bound Sankey chart", {"id": "flow", "component": "SankeyChart", "title": {"@path": "/flow/title"},
                                                "unit": {"@path": "/flow/unit"}, "nodes": {"@path": "/flow/nodes"},
                                                "links": {"@path": "/flow/links"}})],
    },
    "BumpChart": {
        "description": "Bump chart: how the rank of each series changes across periods (1 is best). Use it for a ranking over time. "
                       "Not for the values themselves (use LineChart). It has no unit: ranks are whole numbers.",
        "category": "charts", "tags": ["chart", "bump", "ranking", "over-time"],
        "properties": {
            "title": _data("Chart title."),
            "categories": _data("Array of period labels, in order."),
            "series": _data("Array of {name, ranks}; `ranks` is an array of whole numbers (1 = best) aligned with `categories`."),
        },
        "examples": [_ex("Bound bump chart", {"id": "bump", "component": "BumpChart", "title": {"@path": "/bump/title"},
                                              "categories": {"@path": "/bump/categories"}, "series": {"@path": "/bump/series"}})],
    },
    "SunburstChart": {
        "description": "Sunburst chart: a hierarchy as concentric rings, each slice sized by its value. Use it for a part-to-whole breakdown with levels. "
                       "Not for a flat breakdown (use DonutChart).",
        "category": "charts", "tags": ["chart", "sunburst", "hierarchy", "part-to-whole"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. INR million."),
            "nodes": _data(f"Array of {{id, parent, label, value}} describing a tree; `parent` is a node id or null for a root; a parent's value equals the sum of its children. {NUMBERS}"),
        },
        "examples": [_ex("Bound sunburst chart", {"id": "sun", "component": "SunburstChart", "title": {"@path": "/sun/title"},
                                                  "unit": {"@path": "/sun/unit"}, "nodes": {"@path": "/sun/nodes"}})],
    },
    "BarRaceChart": {
        "description": "Bar race: ranked bars that change from one period to the next. Use it to show a ranking over time as an animation. "
                       "Not for a single period (use BarChart).",
        "category": "charts", "tags": ["chart", "bar-race", "ranking", "over-time", "animation"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. INR million."),
            "frames": _data(f"Array of {{period, entries}}, one frame per period in order; `entries` is an array of {{label, value}} already ranked, best first. {NUMBERS}"),
        },
        "examples": [_ex("Bound bar race", {"id": "race", "component": "BarRaceChart", "title": {"@path": "/race/title"},
                                            "unit": {"@path": "/race/unit"}, "frames": {"@path": "/race/frames"}})],
    },
    "YouDrawItChart": {
        "description": "Estimation chart: the viewer draws their estimate of the hidden points of a series, then the actual line is revealed. "
                       "Use it only when the viewer is invited to estimate. Not for ordinary reporting (use LineChart).",
        "category": "charts", "tags": ["chart", "estimate", "interactive", "line"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. INR million."),
            "seriesName": _data("Name of the series the viewer estimates."),
            "categories": _data("Array of period labels, in order."),
            "points": _data(f"Array of the actual values, one string per category, aligned with `categories`. {NUMBERS}"),
            "revealFrom": _literal("Whole number, at least 1: the index of the first hidden point. The viewer estimates the points from this index onward before the actual line is revealed. Always a literal."),
        },
        "examples": [_ex("Bound estimation chart", {"id": "guess", "component": "YouDrawItChart", "title": {"@path": "/guess/title"},
                                                     "unit": {"@path": "/guess/unit"}, "seriesName": {"@path": "/guess/seriesName"},
                                                     "categories": {"@path": "/guess/categories"}, "points": {"@path": "/guess/points"},
                                                     "revealFrom": 4})],
    },
    "PackedBubbleChart": {
        "description": "Packed bubble chart: one bubble per item, area showing size; `layout` packs them in one cluster, groups them into one cluster per category, "
                       "or spreads them along an axis of a measure (beeswarm). Use it to show how a whole is made of many items and where outliers sit. "
                       "Not for three measures per item (use BubbleChart); it shows composition and spread, never cause.",
        "category": "charts", "tags": ["chart", "bubble", "packed", "story"],
        "properties": {
            "title": _data("Chart title."),
            "unit": _data("Unit of the values, e.g. INR million."),
            "layout": _literal("packed, grouped or beeswarm. packed: one cluster; grouped: one cluster per `group`; beeswarm: spread along the axis of `value`. Always a literal, never bound."),
            "sizeLabel": _data("Label of the measure that sizes the bubble."),
            "groupLabel": _data("Label of the category the bubbles are grouped by."),
            "valueLabel": _data("Label of the measure the beeswarm layout spreads the bubbles along."),
            "points": _data(f"Array of {{label, size, group, value}}, all four strings: `size` and `value` exact decimal strings, `group` a category name; `value` is only used by the beeswarm layout. {NUMBERS}"),
        },
        "examples": [_ex("Bound packed bubble chart", {"id": "packed", "component": "PackedBubbleChart", "title": {"@path": "/packed/title"},
                                                       "unit": {"@path": "/packed/unit"}, "layout": "grouped",
                                                       "sizeLabel": {"@path": "/packed/sizeLabel"}, "groupLabel": {"@path": "/packed/groupLabel"},
                                                       "valueLabel": {"@path": "/packed/valueLabel"}, "points": {"@path": "/packed/points"}})],
    },
}

INSTRUCTIONS_PREAMBLE = """\
ARKA analytics catalog (A2UI v1.0). This catalog has no functions and no official Basic Catalog components.

1. Use only the components listed below, with exactly the listed properties. Any other property is rejected.
2. Component data (texts, tables, series) lives in the surface's data model. Bind a property with {"@path": "/<componentId>/<property>"}; do not inline figures.
3. Financial and analytical figures are exact decimal STRINGS from the owning analytics operation. Never write them as numbers, never round them and never compute them.
4. Platform-owned components and properties (FollowUpButton, KpiCard.actions, BarChart.drillEvent, BarChart.drillHint, LineChart.drillEvent, LineChart.drillHint) are added by the platform after validation. Do not create or set them.
5. A surface has one root Column with id `root`; every other component is reachable from it.
6. Use a StoryDeck only when the answer has an ordered sequence of insights; otherwise use plain charts. Every figure and every caption comes from the owning analytics operation (bind it with @path), and a caption may not make a causal claim the data does not establish. A StoryStep may not contain another StoryDeck (or a StoryStep).
7. Use BulletChart, RadarChart, PictogramChart, BubbleChart, SankeyChart, BumpChart, SunburstChart, BarRaceChart, PackedBubbleChart and YouDrawItChart only when the owning analytics operation supplied their data; a ranking over time is a BumpChart or BarRaceChart, flows are a SankeyChart, a PackedBubbleChart shows composition and spread, and none of them may imply a causal claim; use YouDrawItChart only when the viewer is invited to estimate."""
