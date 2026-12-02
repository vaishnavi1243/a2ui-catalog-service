"""Type-safe models: component definitions and API payloads."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_serializer, model_validator


class ComponentKind(StrEnum):
    STANDARD = "standard"
    CUSTOM = "custom"


class ComponentSource(StrEnum):
    """Where a definition comes from; decides whether it can be deleted through the API."""

    STANDARD = "standard"    # official A2UI Basic Catalog (read-only)
    DEVELOPER = "developer"  # source-controlled, discovered from app/catalog/custom (read-only via API)
    API = "api"              # registered through POST /components, persisted in the JSON store


class RendererInfo(BaseModel):
    """Frontend compatibility metadata. Descriptive only: never executed, not part of the A2UI protocol."""

    renderer_id: str = Field(
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$",
        description="Identifier a frontend maps to its own implementation, e.g. 'custom.status-card'. Not code.",
        examples=["custom.status-card"],
    )
    frameworks: list[Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._-]{1,40}$")]] = Field(
        default_factory=list, max_length=10, description="Frontend frameworks that have an implementation.", examples=[["react"]]
    )
    min_renderer_version: str | None = Field(
        default=None, pattern=r"^[0-9A-Za-z.+-]{1,40}$", description="Oldest renderer version that supports this component.", examples=["1.0.0"]
    )


class PropertyMeta(BaseModel):
    """Application metadata about one property. It describes how the property is used; it is NEVER part of the
    component's JSON Schema and cannot loosen or tighten validation."""

    description: str | None = Field(default=None, description="What the property means to a person or a prompt.")
    binding: Literal["data", "literal"] | None = Field(
        default=None,
        description=(
            "How the owning application's compiler emits the property: `data` = bound with {\"@path\": ...} into the "
            "data model, `literal` = written inline. The schema itself still allows whatever the protocol type allows."
        ),
    )
    platform_owned: bool = Field(
        default=False, description="The platform adds this property after validation; authors and models must not set it."
    )


class ComponentExample(BaseModel):
    title: str
    description: str = ""
    component: dict[str, Any] = Field(description="A complete A2UI component object (with 'id' and 'component').")


class ComponentDeprecation(BaseModel):
    """Why and when an API-managed component was deprecated. A deprecated component stays in the catalog and validates."""

    reason: str = Field(min_length=1, max_length=2000, description="Why the component is deprecated.")
    deprecated_at: str = Field(description="UTC time of the deprecation, ISO 8601 with a `Z` offset.")
    replaced_by: str | None = Field(default=None, description="Name of the component to use instead, if any.")


class ComponentDefinition(BaseModel):
    """One component. `schema_` is the A2UI v1.0 catalog entry (a JSON Schema object)."""

    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(pattern=r"^[A-Z][A-Za-z0-9]*$")
    description: str
    schema_: dict[str, Any] = Field(alias="schema")
    category: str = "other"
    tags: list[str] = Field(default_factory=list)
    examples: list[ComponentExample] = Field(default_factory=list)
    version: str = "1.0.0"
    kind: ComponentKind
    renderer: RendererInfo
    source: ComponentSource | None = None  # derived from `kind` when omitted
    # Application metadata (non-protocol). Lives only under `x-catalogService`; never alters the schema.
    owner: str | None = None  # the application that owns the contract, e.g. "arka"; None for generic components
    platform_owned: bool = False  # the platform (not an author or model) creates instances of this component
    property_meta: dict[str, PropertyMeta] = Field(default_factory=dict)
    deprecation: ComponentDeprecation | None = None  # set only through POST /components/{name}/deprecate

    @model_validator(mode="after")
    def _default_source(self) -> ComponentDefinition:
        if self.source is None:
            self.source = ComponentSource.STANDARD if self.kind == ComponentKind.STANDARD else ComponentSource.DEVELOPER
        return self

    @model_validator(mode="after")
    def _schema_names_component(self) -> ComponentDefinition:
        const = property_schemas(self.schema_).get("component", {}).get("const")
        if const != self.name:
            raise ValueError(f"schema must declare properties.component.const == {self.name!r}, got {const!r}")
        return self

    @property
    def properties(self) -> dict[str, Any]:
        return {k: v for k, v in property_schemas(self.schema_).items() if k != "component"}

    @property
    def required_properties(self) -> list[str]:
        return sorted(p for p in _required(self.schema_) if p != "component")

    @property
    def optional_properties(self) -> list[str]:
        required = set(self.required_properties)
        return sorted(p for p in self.properties if p not in required)


def _walk(schema: dict[str, Any]):
    """Yield the schema and its allOf members (standard components compose via allOf)."""
    yield schema
    for sub in schema.get("allOf", []):
        if isinstance(sub, dict):
            yield from _walk(sub)


def property_schemas(schema: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for part in _walk(schema):
        out.update(part.get("properties", {}))
    return out


def _required(schema: dict[str, Any]) -> list[str]:
    return [r for part in _walk(schema) for r in part.get("required", [])]


class ComponentSummary(BaseModel):
    name: str
    description: str
    kind: ComponentKind
    source: ComponentSource
    category: str
    tags: list[str]
    version: str
    required_properties: list[str]
    optional_properties: list[str]
    renderer: RendererInfo
    owner: str | None = None
    platform_owned: bool = False
    deprecation: ComponentDeprecation | None = Field(default=None, description="Present only for a deprecated API-managed component.")

    @model_serializer(mode="wrap")
    def _omit_absent_deprecation(self, handler: Any) -> dict[str, Any]:
        """Bodies of components that are not deprecated keep exactly the shape they had before deprecation existed."""
        data = handler(self)
        if data.get("deprecation") is None:
            data.pop("deprecation", None)
        return data

    @classmethod
    def of(cls, d: ComponentDefinition) -> ComponentSummary:
        return cls(
            name=d.name, description=d.description, kind=d.kind, source=d.source, category=d.category, tags=d.tags,
            version=d.version, required_properties=d.required_properties,
            optional_properties=d.optional_properties, renderer=d.renderer,
            owner=d.owner, platform_owned=d.platform_owned, deprecation=d.deprecation,
        )


class ComponentDetail(ComponentSummary):
    properties: dict[str, Any]
    schema_: dict[str, Any] = Field(serialization_alias="schema")
    examples: list[ComponentExample]
    property_meta: dict[str, PropertyMeta] = Field(
        default_factory=dict, description="Non-protocol application metadata per property (descriptions, binding, platform ownership)."
    )

    @classmethod
    def of(cls, d: ComponentDefinition) -> ComponentDetail:
        return cls(**ComponentSummary.of(d).model_dump(), properties=d.properties, schema_=d.schema_, examples=d.examples,
                   property_meta=d.property_meta)


STATUS_CARD_EXAMPLE: dict[str, Any] = {
    "name": "StatusCard",
    "description": "A card showing the health of a service or process: a title, a status level and an optional message.",
    "category": "data-display",
    "tags": ["status", "health", "card"],
    "version": "1.0.0",
    "schema": {
        "description": "A card showing the health of a service or process.",
        "properties": {
            "title": {"$ref": "common_types.json#/$defs/DynamicString", "description": "Card heading."},
            "status": {"type": "string", "enum": ["ok", "warning", "error", "unknown"], "description": "Health level."},
            "message": {"$ref": "common_types.json#/$defs/DynamicString", "description": "Optional detail text."},
            "onSelect": {"$ref": "common_types.json#/$defs/Action", "description": "Optional action when the card is selected."},
        },
        "required": ["title", "status"],
    },
    "examples": [
        {
            "title": "Healthy service",
            "description": "Static values.",
            "component": {"id": "apiStatus", "component": "StatusCard", "title": "API", "status": "ok", "message": "All systems normal"},
        },
        {
            "title": "With an action",
            "component": {
                "id": "dbStatus", "component": "StatusCard", "title": {"@path": "/db/name"}, "status": "warning",
                "onSelect": {"event": {"name": "openDbDetails"}},
            },
        },
    ],
    "renderer": {"renderer_id": "custom.status-card", "frameworks": ["react"], "min_renderer_version": "1.0.0"},
}


class ComponentCreate(BaseModel):
    """Request body for registering an API-managed custom component.

    `schema` describes only the component's own properties; the service adds the protocol parts
    (the `component` const, `weight`, required `component`). See the example.
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True, json_schema_extra={"examples": [STATUS_CARD_EXAMPLE]})

    name: str = Field(
        min_length=2, max_length=64, pattern=r"^[A-Z][A-Za-z0-9]*$",
        description="Unique PascalCase component name. Must not collide with any standard, developer-defined or registered component.",
        examples=["StatusCard"],
    )
    description: str = Field(min_length=1, max_length=2000, description="What the component is for (shown to people and in LLM instructions).")
    category: str = Field(default="other", pattern=r"^[a-z][a-z0-9-]{0,39}$", description="Lowercase grouping label.", examples=["data-display"])
    tags: list[Annotated[str, StringConstraints(min_length=1, max_length=40)]] = Field(default_factory=list, max_length=20, description="Free-form search tags.")
    version: str = Field(
        default="1.0.0", pattern=r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$", description="The component's own semantic version.", examples=["1.0.0"]
    )
    schema_: dict[str, Any] = Field(
        alias="schema",
        description=(
            "Property definitions as JSON Schema. Allowed top-level keys: `properties` (required), `required`, `description`, `type: object`. "
            "`$ref` may only point at the official common types (e.g. `common_types.json#/$defs/DynamicString`). "
            "Do not declare `component`, `id` or `weight`: they are added for you."
        ),
    )
    examples: list[ComponentExample] = Field(
        default_factory=list, max_length=10,
        description="Usage examples. Each is validated against the resulting catalog and must pass.",
    )
    renderer: RendererInfo = Field(description="Descriptive metadata for frontends. Never executed.")


class CatalogRef(BaseModel):
    """Which catalog an answer came from."""

    slug: str = Field(description="URL name of the catalog, e.g. `default` or `arka`.")
    catalog_id: str = Field(description="The catalog's A2UI `catalogId`.")
    version: str = Field(description="The catalog's own version (`x-catalogService.catalogVersion`).")


class ComponentList(BaseModel):
    total: int
    components: list[ComponentSummary]
    catalog: CatalogRef | None = Field(default=None, description="The catalog these components belong to.")


class ValidateRequest(BaseModel):
    """Provide exactly one of `component` or `payload`."""

    component: dict[str, Any] | None = Field(default=None, description="A single A2UI component object.")
    payload: dict[str, Any] | list[Any] | None = Field(
        default=None, description="An A2UI v1.0 message, or a list of messages (e.g. updateComponents)."
    )
    partial: bool = Field(
        default=False,
        description=(
            "Payload only: treat it as a fragment of a surface that already exists elsewhere. Skips the checks that "
            "need the whole surface (missing root, orphans, dangling references, createSurface-before-update). "
            "Component, path, function and action checks still run."
        ),
    )

    @model_validator(mode="after")
    def _exactly_one(self) -> ValidateRequest:
        if (self.component is None) == (self.payload is None):
            raise ValueError("provide exactly one of 'component' or 'payload'")
        return self


class ValidationIssue(BaseModel):
    code: str = Field(description="Stable machine-readable error code.")
    message: str = Field(description="Human-readable explanation.")
    path: str = Field(description="Location in the submitted request body (JSON-pointer style); '' means the root.")
    component_id: str | None = Field(default=None, description="Component the error concerns, when applicable.")
    surface_id: str | None = Field(default=None, description="Surface the error concerns, when applicable.")
    reference: str | None = Field(default=None, description="Referenced component id, for reference errors.")


class ValidationResult(BaseModel):
    valid: bool = Field(description="True when `errors` is empty.")
    errors: list[ValidationIssue] = Field(default_factory=list, description="All problems found (not just the first).")
    checked_components: int = Field(default=0, description="Number of component objects examined.")
    catalog: CatalogRef | None = Field(default=None, description="The catalog the input was validated against.")

    model_config = {"json_schema_extra": {"examples": [
        {"valid": True, "errors": [], "checked_components": 1},
        {"valid": False, "checked_components": 2, "errors": [{
            "code": "dangling_reference", "message": "Component 'root' references 'zz' in 'children[0]', but no component has that id.",
            "path": "/1/updateComponents/components/0/children/0", "component_id": "root", "surface_id": "dash", "reference": "zz"}]},
    ]}}


# ---- custom component lifecycle (draft -> published -> deprecated) ---------------------------------
class DraftRecord(BaseModel):
    """A component definition that is stored but not yet in the catalog."""

    name: str
    version: str
    status: Literal["draft"] = "draft"
    created_at: str = Field(description="UTC creation time (ISO 8601, `Z`).")
    updated_at: str = Field(description="UTC time of the last replacement (ISO 8601, `Z`).")
    definition: ComponentCreate = Field(description="The submitted definition, exactly as `POST /drafts` or `PUT /drafts/{name}` received it.")


class DraftList(BaseModel):
    total: int
    drafts: list[DraftRecord]


class ComponentRevision(BaseModel):
    """One immutable published revision of an API-managed component."""

    version: str = Field(description="The component's own SemVer.")
    status: Literal["published", "deprecated"]
    sha256: str = Field(description="sha256 (hex) of the canonical JSON of the component definition (deprecation notice excluded).")
    published_at: str
    deprecated_at: str | None = None
    deprecation: ComponentDeprecation | None = None


class StoredRevision(ComponentRevision):
    """A revision as persisted: with the definition it froze."""

    definition: ComponentDefinition


class ComponentHistory(BaseModel):
    name: str
    live_version: str | None = Field(description="Version currently in the catalog; null when the component was deleted.")
    revisions: list[ComponentRevision]


class ComponentRevisionDetail(ComponentRevision):
    component: ComponentDetail = Field(description="The definition frozen in this revision.")


class DeprecateComponentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000, description="Why the component is deprecated.", examples=["Superseded by StatusCardV2."])
    replaced_by: str | None = Field(
        default=None, pattern=r"^[A-Z][A-Za-z0-9]*$", description="Name of an existing component of this catalog to use instead.", examples=["StatusCardV2"]
    )
