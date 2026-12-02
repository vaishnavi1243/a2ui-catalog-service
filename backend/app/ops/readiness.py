"""Readiness: can this instance serve traffic right now?

Checks (each failure is a reason; any reason means 503):
* `catalogues`: the hub is loaded and every catalogue builds its document;
* `stores`: the component and version store files still parse and validate (re-checked only when a file's size or mtime
  changed since the last probe, so polling is cheap). Startup already refuses a corrupt store; this catches damage
  done to a file afterwards;
* `data_dir` and `audit`: the directories/files the service writes to are writable.

Reasons are generic on purpose (no file system paths): the endpoint is unauthenticated. The details go to the log.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.catalog.store import CustomComponentStore, StoreError
from app.catalog.versions import CatalogVersionStore
from app.ops.audit import AuditLog

logger = logging.getLogger("a2ui.ready")


@dataclass
class Reason:
    check: str
    detail: str


def _signature(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _dir_writable(directory: Path) -> bool:
    ancestor = directory
    while not ancestor.exists() and ancestor != ancestor.parent:
        ancestor = ancestor.parent
    return ancestor.is_dir() and os.access(ancestor, os.W_OK | os.X_OK)


class Readiness:
    def __init__(self, data_dir: Path, audit: AuditLog) -> None:
        self.data_dir = Path(data_dir)
        self.audit = audit
        self._lock = threading.Lock()
        self._verified: dict[Path, tuple[int, int] | None] = {}  # path -> signature that last validated

    def evaluate(self, hub: Any | None) -> list[Reason]:
        reasons: list[Reason] = []
        if hub is None:
            return [Reason("catalogues", "the catalogues are not loaded")]
        services = hub.services()
        if not services:
            reasons.append(Reason("catalogues", "no catalogue is served"))
        for slug, svc in services:
            try:
                svc.document  # noqa: B018  (building it is the check)
            except Exception:  # noqa: BLE001
                logger.exception("catalogue %s cannot build its document", slug)
                reasons.append(Reason("catalogues", f"catalogue '{slug}' cannot build its document"))
            reasons.extend(self._stores(slug, svc))
        if not _dir_writable(self.data_dir):
            reasons.append(Reason("data_dir", "the data directory is not writable"))
        ok, why = self.audit.writable()
        if not ok:
            reasons.append(Reason("audit", why))
        return reasons

    def _stores(self, slug: str, svc: Any) -> list[Reason]:
        out: list[Reason] = []
        probes = []
        if svc.store is not None:
            probes.append(("component", svc.store.path, lambda p=svc.store.path: CustomComponentStore(p.parent, p.name).load_state()))
        if svc.versions.store is not None:
            vpath = svc.versions.store.path
            probes.append(("version", vpath, lambda p=vpath: CatalogVersionStore(p.parent, slug).load()))
        for kind, path, load in probes:
            signature = _signature(path)
            with self._lock:
                if path in self._verified and self._verified[path] == signature:
                    continue
            if signature is None:
                continue  # no file yet: an empty store, created by the first write
            try:
                load()
            except StoreError as exc:
                logger.error("readiness: %s", exc)
                out.append(Reason("stores", f"the {kind} store of catalogue '{slug}' is unreadable or corrupted"))
            else:
                with self._lock:
                    self._verified[path] = signature
        return out
