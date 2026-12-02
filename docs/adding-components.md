# Adding a custom component

Two ways. **Developer-defined** (this page): a folder in source control. **API-managed**: `POST /api/v1/catalog/components`,
persisted to `data/custom_components.json` (see the README). Developer-defined components can never be deleted through the API,
and names are unique across all sources.

## Developer-defined: add a folder

You add a component by adding a folder. The registry, builder, validator and API are not edited.

## Steps

1. Create `backend/app/catalog/custom/<snake_name>/` with two files.
2. `definition.py` builds a `ComponentDefinition` named `DEFINITION`.
3. `__init__.py` exports it: `from .definition import DEFINITION`. (Export `DEFINITIONS` as a list for several.)
4. Restart the service. `discover()` imports every sub-package of `custom/` at startup and registers it.

```python
# backend/app/catalog/custom/badge/definition.py
from app.catalog.models import ComponentDefinition, ComponentExample, ComponentKind, RendererInfo
from app.catalog.schema_helpers import component_schema, dynamic_string

DEFINITION = ComponentDefinition(
    name="Badge",                                   # PascalCase, unique across standard + custom
    description="A small status label.",
    schema=component_schema(
        "Badge", "A small status label.",
        {
            "text": dynamic_string("Label text."),
            "tone": {"type": "string", "enum": ["info", "warn", "error"], "default": "info"},
        },
        required=["text"],
    ),
    category="display",
    tags=["status", "label"],
    version="1.0.0",                                # your component's own version
    kind=ComponentKind.CUSTOM,
    renderer=RendererInfo(renderer_id="custom.badge", frameworks=["react"]),  # what a frontend maps to its code
    examples=[ComponentExample(title="Info badge",
                               component={"id": "status", "component": "Badge", "text": "Live"})],
)
```

That is all: `GET /components/Badge`, the generated catalog, `/schema`, `/instructions` and `/validate` all pick it up.

## Rules that keep it protocol-compatible

* **Reference official types** through `schema_helpers` instead of inventing structures:
  `dynamic_string`, `dynamic_number`, `dynamic_value` give the standard literal / `{"@path": ...}` / function-call forms.
  `ref("ChildList")`, `ref("Child")` and `ref("ComponentId")` declare child references; surfaces using them get dangling-reference,
  orphan and cycle checks automatically (verified by `test_custom_container_components_get_reference_validation`).
  `ref("Action")` declares an interactive action; it gets action validation.
* `component_schema` adds the required `component` const and the `weight` property. **Do not** set
  `unevaluatedProperties` yourself: the protocol's outer wrapper rejects unknown properties for every component.
* Component names must match `^[A-Z][A-Za-z0-9]*$`; the model rejects a schema whose `component` const differs from `name`.
* Example component ids must be valid identifiers (`kpiRevenue`, not `kpi-revenue`) and use `{"@path": ...}` for bindings.
  Every registered example is validated by `test_all_examples_valid_against_catalog`, so a bad example fails the build.
* Duplicate names, including a clash with a standard component, raise `DuplicateComponentError` at startup.

## Registering at runtime (embedding the service in Python)

```python
service.registry.register(DEFINITION)     # raises DuplicateComponentError if the name exists
```

The catalog, schema, instructions and validator are rebuilt automatically on the next request (registry `revision`).
For registration without a code change, use `POST /api/v1/catalog/components` (persisted, deletable via the API).

## Checking your component

```bash
cd backend
.venv/bin/python -m pytest -q                      # examples are validated against your schema
curl -s localhost:8000/api/v1/catalog/components/Badge
```

A frontend renderer for the component is a separate concern; the service only publishes `renderer.renderer_id` for it.
