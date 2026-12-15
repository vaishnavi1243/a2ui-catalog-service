"""Binds registry, builder, validator and the custom-component store.

Derived artifacts (catalog JSON, validator) are rebuilt when the registry revision changes. API-driven
registration/deletion are serialised by one lock and are all-or-nothing: the store is written first and the
registry only changes after the write succeeded, so a failed write leaves both untouched.
"""

from __future__ import annotations

import copy
import threading
from pathlib import Path
from typing import Any

from app.core.config import Settings

from . import standard
from .builder import CatalogBuilder
from .config import CatalogConfig, default_config
from .clock import utc_now
from .definitions import build_definition, verify_in_catalog
from .models import (
    ComponentCreate,
    ComponentDefinition,
    ComponentDeprecation,
    ComponentSource,
    DraftRecord,
    StoredRevision,
)
from .registry import ComponentRegistry, DuplicateComponentError, UnknownComponentError
from .semver import SemVer
from .store import CustomComponentStore, StoreError, StoreState, definition_sha256
from .validator import CatalogValidator
from .versions import CatalogVersionRecord, CatalogVersions, CatalogVersionStore


class ProtectedComponentError(Exception):
    """Standard and developer-defined components cannot be deleted through the API."""

    def __init__(self, name: str, source: ComponentSource) -> None:
        super().__init__(f"Component '{name}' is a {source} component and is read-only through the API.")
        self.name, self.source = name, source


class StoreConflictError(StoreError):
    pass


class ComponentVersionImmutableError(Exception):
    """A revision with this name and version was published before with different content."""

    def __init__(self, name: str, version: str) -> None:
        super().__init__(
            f"Component '{name}' version {version} was already published with different content. A published revision is "
            "immutable: publish the change under a higher version."
        )


class ComponentVersionNotHigherError(Exception):
    def __init__(self, name: str, version: str, live: str) -> None:
        super().__init__(f"Component '{name}' is published at {live}; a new version must be higher than that, got {version}.")


class UnknownDraftError(KeyError):
    pass


class DraftExistsError(Exception):
    pass


class DraftNameMismatchError(ValueError):
    pass


class ComponentAlreadyDeprecatedError(Exception):
    pass


class InvalidReplacementError(ValueError):
    pass


class UnknownRevisionError(KeyError):
    pass


class CatalogService:
    def __init__(
        self,
        registry: ComponentRegistry,
        settings: Settings | CatalogConfig,
        store: CustomComponentStore | None = None,
        versions: CatalogVersions | None = None,
        state: StoreState | None = None,
    ) -> None:
        self.registry = registry
        # One service = one catalog. `settings` (kept under this name for compatibility) is the catalog's config;
        # a plain Settings object means the generic default catalog.
        self.config: CatalogConfig = settings if isinstance(settings, CatalogConfig) else default_config(settings)
        self.settings = self.config
        self.store = store
        self.versions = versions if versions is not None else CatalogVersions()
        self._builder = CatalogBuilder(registry, self.config)
        self._cache: tuple[int, dict[str, Any], CatalogValidator] | None = None
        self._lock = threading.RLock()
        state = state or StoreState(components=self.api_definitions())
        self._drafts: dict[str, DraftRecord] = {d.name: d for d in state.drafts}
        self._history: dict[str, list[StoredRevision]] = {n: list(r) for n, r in state.history.items()}
        for d in self.api_definitions():  # a component without history (older stores) is its own first revision
            if not any(r.version == d.version for r in self._history.get(d.name, [])):
                self._history.setdefault(d.name, []).append(self._revision(d))

    @classmethod
    def default(cls, settings: Settings) -> CatalogService:
        """The generic catalog: standard + developer-defined + saved API-managed components.
        Raises StoreError (startup fails) if the store is bad."""
        return cls.for_config(default_config(settings), settings.data_dir)

    @classmethod
    def for_config(cls, config: CatalogConfig, data_dir: Path) -> CatalogService:
        """Build one catalog: its standard components (if it has any), its developer-defined components and its own
        saved API-managed components (stored in a file named for the catalog, so catalogs never share state). Its
        published versions come from their own store file. Any corrupted store stops startup."""
        registry = ComponentRegistry()
        if config.include_standard:
            registry.register_many(standard.definitions(config.protocol_version))
        registry.register_many(config.developer_components())
        store = CustomComponentStore(data_dir, config.store_filename)
        state = store.load_state()
        saved = state.components
        for d in saved:
            try:
                registry.register(d)
            except DuplicateComponentError as exc:
                raise StoreConflictError(
                    f"Saved component '{d.name}' in {store.path} collides with an existing component ({exc}). "
                    "Rename or remove it in the store file; the service will not discard it."
                ) from exc
        versions = CatalogVersions.load(CatalogVersionStore(data_dir, config.slug))
        service = cls(registry, config, store, versions, state)
        if saved:
            _ = service.validator  # fail fast if the saved definitions cannot produce a loadable catalog
        return service

    # ---- derived artifacts --------------------------------------------------------------
    def _ensure(self) -> tuple[dict[str, Any], CatalogValidator]:
        with self._lock:
            revision = self.registry.revision  # read BEFORE building so a stale build is never tagged as current
            if self._cache is None or self._cache[0] != revision:
                doc = self._builder.build()
                self._cache = (revision, doc, CatalogValidator(doc))
            return self._cache[1], self._cache[2]

    @property
    def document(self) -> dict[str, Any]:
        return self._ensure()[0]

    @property
    def validator(self) -> CatalogValidator:
        return self._ensure()[1]

    def instructions(self) -> str:
        return self._builder.instructions()

    # ---- published catalogue versions -----------------------------------------------------
    def publish_version(self, version: str | None, notes: str | None) -> tuple[CatalogVersionRecord, bool]:
        """Freeze the live document as `version` (default: the catalogue's own `catalogVersion`).
        Returns (record, created). Raises ValueError (not SemVer), CatalogVersionConflictError or StoreError."""
        with self._lock:  # document and definitions are read under one lock so they describe the same registry state
            chosen = version if version is not None else self.config.catalog_version
            SemVer.parse(chosen)
            return self.versions.publish(chosen, self.document, copy.deepcopy(self.registry.list()), notes)

    # ---- API-managed components ----------------------------------------------------------
    def api_definitions(self) -> list[ComponentDefinition]:
        return self.registry.list(source=ComponentSource.API)

    def _revision(self, definition: ComponentDefinition) -> StoredRevision:
        deprecation = definition.deprecation
        return StoredRevision(
            version=definition.version, status="deprecated" if deprecation else "published", sha256=definition_sha256(definition),
            published_at=utc_now(), deprecated_at=deprecation.deprecated_at if deprecation else None, deprecation=deprecation,
            definition=definition,
        )

    def _require_store(self) -> CustomComponentStore:
        if self.store is None:
            raise StoreError("This service instance has no component store configured.")
        return self.store

    def _save(self, components: list[ComponentDefinition], drafts: dict[str, DraftRecord], history: dict[str, list[StoredRevision]]) -> None:
        self._require_store().save_state(StoreState(components=components, drafts=list(drafts.values()), history=history))

    def _history_with(self, definition: ComponentDefinition) -> dict[str, list[StoredRevision]]:
        """The history after publishing `definition`. Raises ComponentVersionImmutableError when its name and version were
        published before with other content; the same content adds nothing."""
        history = {n: list(r) for n, r in self._history.items()}
        revisions = history.setdefault(definition.name, [])
        digest = definition_sha256(definition)
        for rev in revisions:
            if rev.version == definition.version:
                if rev.sha256 != digest:
                    raise ComponentVersionImmutableError(definition.name, definition.version)
                return history
        revisions.append(self._revision(definition))
        return history

    def register_api_component(self, create: ComponentCreate) -> ComponentDefinition:
        """Validate, persist, then register. Raises DuplicateComponentError, DefinitionError, ComponentVersionImmutableError
        or StoreError.

        On any failure neither the registry nor the store file has changed."""
        with self._lock:
            self._require_store()
            if create.name in self.registry:
                existing = self.registry.get(create.name)
                raise DuplicateComponentError(
                    f"Component '{create.name}' already exists ({existing.source}); choose another name."
                )
            definition = build_definition(create)
            verify_in_catalog(definition, self.registry, self.config)
            history = self._history_with(definition)
            self._save([*self.api_definitions(), definition], self._drafts, history)  # raises StoreWriteError, registry untouched
            self.registry.register(definition)  # cannot clash: checked under the same lock
            self._history = history
            return definition

    def delete_api_component(self, name: str) -> None:
        """Raises UnknownComponentError or ProtectedComponentError; StoreError leaves everything unchanged.
        The component's history stays: published revisions are never erased."""
        with self._lock:
            existing = self.registry.get(name)
            if existing.source != ComponentSource.API:
                raise ProtectedComponentError(name, existing.source)
            self._require_store()
            self._save([d for d in self.api_definitions() if d.name != name], self._drafts, self._history)
            self.registry.unregister(name)

    # ---- drafts ------------------------------------------------------------------------------
    def _check_draft_name(self, create: ComponentCreate) -> None:
        if create.name not in self.registry:
            return
        live = self.registry.get(create.name)
        if live.source != ComponentSource.API:
            raise DuplicateComponentError(f"Component '{create.name}' already exists ({live.source}); choose another name.")
        if SemVer.parse_lenient(create.version) <= SemVer.parse_lenient(live.version):
            raise ComponentVersionNotHigherError(create.name, create.version, live.version)

    def list_drafts(self) -> list[DraftRecord]:
        with self._lock:
            return sorted(self._drafts.values(), key=lambda d: d.name)

    def get_draft(self, name: str) -> DraftRecord:
        with self._lock:
            try:
                return self._drafts[name]
            except KeyError:
                raise UnknownDraftError(name) from None

    def create_draft(self, create: ComponentCreate) -> DraftRecord:
        """Store a definition without publishing it. It is checked structurally now and in full when published.
        Raises DefinitionError, DuplicateComponentError, ComponentVersionNotHigherError, DraftExistsError or StoreError."""
        with self._lock:
            self._require_store()
            if create.name in self._drafts:
                raise DraftExistsError(f"A draft of '{create.name}' already exists; replace it with PUT or delete it first.")
            self._check_draft_name(create)
            build_definition(create)
            now = utc_now()
            draft = DraftRecord(name=create.name, version=create.version, created_at=now, updated_at=now, definition=create)
            drafts = {**self._drafts, create.name: draft}
            self._save(self.api_definitions(), drafts, self._history)
            self._drafts = drafts
            return draft

    def replace_draft(self, name: str, create: ComponentCreate) -> DraftRecord:
        with self._lock:
            self._require_store()
            current = self.get_draft(name)
            if create.name != name:
                raise DraftNameMismatchError(f"The body names '{create.name}' but the draft is '{name}'.")
            self._check_draft_name(create)
            build_definition(create)
            draft = current.model_copy(update={"version": create.version, "updated_at": utc_now(), "definition": create})
            drafts = {**self._drafts, name: draft}
            self._save(self.api_definitions(), drafts, self._history)
            self._drafts = drafts
            return draft

    def delete_draft(self, name: str) -> None:
        with self._lock:
            self._require_store()
            self.get_draft(name)
            drafts = {n: d for n, d in self._drafts.items() if n != name}
            self._save(self.api_definitions(), drafts, self._history)
            self._drafts = drafts

    def publish_draft(self, name: str) -> tuple[ComponentDefinition, bool]:
        """Validate exactly as POST /components does, then make the draft the live component and append an immutable
        revision. Returns (definition, created); publishing content identical to the live revision changes nothing
        (created=False) and consumes the draft. Raises UnknownDraftError, DefinitionError, DuplicateComponentError,
        ComponentVersionNotHigherError, ComponentVersionImmutableError or StoreError (nothing changed)."""
        with self._lock:
            self._require_store()
            draft = self.get_draft(name)
            definition = build_definition(draft.definition)
            live = self.registry.get(name) if name in self.registry else None
            if live is not None:
                if live.source != ComponentSource.API:
                    raise DuplicateComponentError(f"Component '{name}' already exists ({live.source}); choose another name.")
                if definition.version == live.version:
                    if definition_sha256(definition) != definition_sha256(live):
                        raise ComponentVersionImmutableError(name, definition.version)
                    drafts = {n: d for n, d in self._drafts.items() if n != name}
                    self._save(self.api_definitions(), drafts, self._history)
                    self._drafts = drafts
                    return live, False
                if SemVer.parse_lenient(definition.version) < SemVer.parse_lenient(live.version):
                    raise ComponentVersionNotHigherError(name, definition.version, live.version)
            verify_in_catalog(definition, self.registry, self.config, replacing=name if live is not None else None)
            history = self._history_with(definition)
            drafts = {n: d for n, d in self._drafts.items() if n != name}
            components = [definition if d.name == name else d for d in self.api_definitions()]
            if live is None:
                components.append(definition)
            self._save(components, drafts, history)
            if live is None:
                self.registry.register(definition)
            else:
                self.registry.replace(definition)
            self._history, self._drafts = history, drafts
            return definition, True

    # ---- deprecation and history ---------------------------------------------------------------
    def deprecate_api_component(self, name: str, reason: str, replaced_by: str | None) -> ComponentDefinition:
        """Mark a live API component deprecated; it stays in the catalogue and keeps validating. Raises
        UnknownComponentError, ProtectedComponentError, ComponentAlreadyDeprecatedError, InvalidReplacementError or StoreError."""
        with self._lock:
            existing = self.registry.get(name)
            if existing.source != ComponentSource.API:
                raise ProtectedComponentError(name, existing.source)
            if existing.deprecation is not None:
                raise ComponentAlreadyDeprecatedError(f"Component '{name}' is already deprecated.")
            if replaced_by is not None and (replaced_by == name or replaced_by not in self.registry):
                raise InvalidReplacementError(f"replaced_by '{replaced_by}' must be another component of this catalog.")
            self._require_store()
            notice = ComponentDeprecation(reason=reason, deprecated_at=utc_now(), replaced_by=replaced_by)
            updated = existing.model_copy(update={"deprecation": notice})
            history = {n: list(r) for n, r in self._history.items()}
            history[name] = [
                r.model_copy(update={"status": "deprecated", "deprecated_at": notice.deprecated_at, "deprecation": notice})
                if r.version == existing.version else r
                for r in history[name]
            ]
            self._save([updated if d.name == name else d for d in self.api_definitions()], self._drafts, history)
            self.registry.replace(updated)
            self._history = history
            return updated

    def component_history(self, name: str) -> tuple[str | None, list[StoredRevision]]:
        """(live version or None, revisions oldest SemVer first). Raises UnknownComponentError for a name that is neither
        live nor has a history. Standard and developer components have no managed history (empty list)."""
        with self._lock:
            live = self.registry.get(name).version if name in self.registry else None
            if live is None and name not in self._history:
                raise UnknownComponentError(name)
            revisions = sorted(self._history.get(name, []), key=lambda r: SemVer.parse_lenient(r.version))
            return live, revisions

    def component_revision(self, name: str, version: str) -> StoredRevision:
        _, revisions = self.component_history(name)
        for rev in revisions:
            if rev.version == version:
                return rev
        raise UnknownRevisionError(version)
