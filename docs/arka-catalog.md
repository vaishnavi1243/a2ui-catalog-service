# The ARKA catalog

`GET /api/v1/catalogs/arka` serves the ARKA analytics catalog, `urn:arka:catalog:analytics:1.9.0`, version `1.9.0`, 29 components. The served document hashes to
`e2ee8e1dd1dd380c46c17f4e4b63dd12ce3816fc8c0dcd5fa12256f844da5e84`, the value in ARKA's catalogue lock (see [versioning.md](versioning.md)).

## Where the schemas come from

`backend/app/catalogs/arka/contract/a2ui-analytics-catalog.v1.json` is ARKA's catalogue document, copied **unmodified**
from ARKA's `contracts/registry/a2ui-analytics-catalog.v1.json` (file sha256 `f6e99e95...`; this is the hash of the file, not the catalogue hash above). The service never retypes a
schema: each component's definition wraps the contract's entry as is. Application metadata is in `metadata.py`.

To take a new ARKA release: replace the JSON, update the version in the file name's catalog id (it is read from the document),
add or adjust `metadata.py` entries (loading fails if the two disagree on which components exist), run the tests. To check
for drift against ARKA's working copy: `ARKA_CATALOG_PATH=/path/to/a2ui-analytics-catalog.v1.json pytest tests/test_arka_catalog.py`.

## The 29 components

| Component | Required | Optional | Platform-owned |
|---|---|---|---|
| `Column` | `children` | | |
| `Text` | `text` | | |
| `Notice` | `tone` (INFO/WARNING/ERROR), `text` | | |
| `KpiCard` | `title`, `subtitle`, `highlights` | `delta`, `actions` | `actions` |
| `FollowUpButton` | `label`, `action` | | the whole component |
| `DataTable` | `caption`, `columns`, `rows` | | |
| `BarChart` | `title`, `unit`, `bars` | `orientation` (VERTICAL/HORIZONTAL), `drillEvent`, `drillHint` | `drillEvent`, `drillHint` |
| `LineChart` | `title`, `unit`, `categories`, `series` | `target` | |
| `DonutChart` | `title`, `unit`, `slices` | | |
| `WaterfallChart` | `title`, `unit`, `steps` | | |
| `TreemapChart` | `title`, `unit`, `nodes` | | |
| `ScatterChart` | `title`, `unit`, `points` | `xLabel`, `yLabel` | |
| `HeatmapChart` | `title`, `unit`, `cells` | | |
| `StackedBarChart` | `title`, `unit`, `categories`, `series` | `orientation` (VERTICAL/HORIZONTAL) | |
| `GaugeChart` | `title`, `unit`, `value`, `max` | `min`, `target` | |
| `VegaLiteChart` | `title`, `unit`, `mark`, `encoding`, `data` | `description` | |
| `FlourishChart` | `title`, `visualizationId`, `template` | `description` | |
| `StoryDeck` | `title`, `steps` | `mode` (CLICK/SCROLL) | |
| `StoryStep` | `headline`, `caption`, `children` | `notes` | |
| `BulletChart` | `title`, `unit`, `rows` | | |
| `RadarChart` | `title`, `unit`, `axes`, `profiles` | | |
| `PictogramChart` | `title`, `unit`, `perIcon`, `rows` | | |
| `BubbleChart` | `title`, `unit`, `xLabel`, `yLabel`, `sizeLabel`, `points` | | |
| `SankeyChart` | `title`, `unit`, `nodes`, `links` | | |
| `BumpChart` | `title`, `categories`, `series` (no `unit`) | | |
| `SunburstChart` | `title`, `unit`, `nodes` | | |
| `BarRaceChart` | `title`, `unit`, `frames` | | |
| `YouDrawItChart` | `title`, `unit`, `seriesName`, `categories`, `points`, `revealFrom` (integer, minimum 1, literal) | | |
| `PackedBubbleChart` | `title`, `unit`, `layout` (packed/grouped/beeswarm, literal), `sizeLabel`, `groupLabel`, `valueLabel`, `points` (`{label, size, group, value}`, all strings; `value` only for beeswarm) | | |

Every schema is closed (`unevaluatedProperties: false`): any other property, including the protocol's `weight`,
`accessibility` and `metadata`, is rejected. Properties typed `DynamicValue` (`highlights`, `rows`, `bars`, ...) accept a literal
or a `{"@path": "/<id>/<property>"}` binding, exactly as in ARKA.

## Metadata (non-protocol)

Under `x-catalogService.components.<Name>` and in `GET .../components/{name}`: `category`, `tags`, `version`, `examples`,
`renderer` (descriptive), `owner` (`arka`), `platform_owned`, and `property_meta` per property: `description`, `binding`
(`data` = ARKA's compiler binds it with `@path`; `literal` = written inline) and `platform_owned`. None of it is inside a schema.

## How it differs from `default`

| | `default` | `arka` |
|---|---|---|
| Components | 18 official + 3 custom | 29, all ARKA's |
| `KpiCard` | `label`, `value` (a formatted string), `delta` number, `trend` | `title`, `subtitle`, `highlights` (array of `{label, value}`), `delta` object, `actions` |
| `DataTable` | `columns` a literal array (no `@path`) | `caption`, `columns` and `rows` may be `@path` bindings |
| Charts | `RevenueChart` (numbers) | `BarChart`, `LineChart` (exact decimal strings) |
| Strictness | open entry, closed by the service's wrapper | each entry closes itself (ARKA's contract) |
| Functions | the 14 official functions | none |

## Exact decimal strings

ARKA carries every figure as an exact decimal string (`"1420.245"`). The contract types those arrays as `DynamicValue`, so the
**schema cannot enforce strings**; ARKA's compiler does. The service keeps the convention visible (instructions, property
descriptions) and the tests prove every figure in ARKA's real message sets is a string and that validation never alters them.

## Not in this catalog

No `RevenueChart`, no official components, no functions. ARKA's fixture for visual forms (`a2ui-v1-visual-forms.json`) is
ARKA's stored-answer shape, not A2UI messages, so it is not used.
