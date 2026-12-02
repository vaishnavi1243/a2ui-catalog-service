"""Custom components. Drop a sub-package here that exports `DEFINITION` (or `DEFINITIONS`)
and it is registered automatically. No registry or API code changes required."""

from __future__ import annotations

import importlib
import pkgutil

from app.catalog.models import ComponentDefinition


def discover() -> list[ComponentDefinition]:
    found: list[ComponentDefinition] = []
    for mod in pkgutil.iter_modules(__path__):
        if not mod.ispkg:
            continue
        pkg = importlib.import_module(f"{__name__}.{mod.name}")
        if hasattr(pkg, "DEFINITIONS"):
            found.extend(pkg.DEFINITIONS)
        elif hasattr(pkg, "DEFINITION"):
            found.append(pkg.DEFINITION)
    return found
