"""Central component registry. Knows nothing about specific components."""

from __future__ import annotations

import threading

from .models import ComponentDefinition, ComponentKind, ComponentSource


class DuplicateComponentError(ValueError):
    pass


class UnknownComponentError(KeyError):
    pass


class ComponentRegistry:
    def __init__(self) -> None:
        self._components: dict[str, ComponentDefinition] = {}
        self._lock = threading.RLock()  # readers run in a thread pool while the API mutates
        self.revision = 0  # bumped on every change so derived artifacts can be cached safely

    def register(self, definition: ComponentDefinition) -> ComponentDefinition:
        with self._lock:
            if definition.name in self._components:
                existing = self._components[definition.name]
                raise DuplicateComponentError(
                    f"Component {definition.name!r} is already registered ({existing.source} {existing.kind} v{existing.version})."
                )
            self._components[definition.name] = definition
            self.revision += 1
            return definition

    def replace(self, definition: ComponentDefinition) -> ComponentDefinition:
        """Swap the definition of an already registered component (a new version or a deprecation)."""
        with self._lock:
            if definition.name not in self._components:
                raise UnknownComponentError(definition.name)
            self._components[definition.name] = definition
            self.revision += 1
            return definition

    def unregister(self, name: str) -> ComponentDefinition:
        with self._lock:
            try:
                removed = self._components.pop(name)
            except KeyError:
                raise UnknownComponentError(name) from None
            self.revision += 1
            return removed

    def register_many(self, definitions: list[ComponentDefinition]) -> None:
        for d in definitions:
            self.register(d)

    def get(self, name: str) -> ComponentDefinition:
        try:
            return self._components[name]
        except KeyError:
            raise UnknownComponentError(name) from None

    def __contains__(self, name: object) -> bool:
        return name in self._components

    def names(self) -> list[str]:
        with self._lock:
            return list(self._components)

    def list(
        self,
        *,
        kind: ComponentKind | None = None,
        source: ComponentSource | None = None,
        category: str | None = None,
        tag: str | None = None,
        q: str | None = None,
    ) -> list[ComponentDefinition]:
        out = []
        with self._lock:
            snapshot = list(self._components.values())
        for d in snapshot:
            if kind and d.kind != kind:
                continue
            if source and d.source != source:
                continue
            if category and d.category.lower() != category.lower():
                continue
            if tag and tag.lower() not in (t.lower() for t in d.tags):
                continue
            if q and q.lower() not in f"{d.name} {d.description} {' '.join(d.tags)}".lower():
                continue
            out.append(d)
        return out
