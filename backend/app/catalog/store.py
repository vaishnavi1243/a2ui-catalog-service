"""File-backed JSON store for API-managed custom components.

Single service instance only: writes are atomic on disk (temp file + fsync + os.replace) and serialised
in-process by the caller's lock, but there is NO cross-process locking. Two service processes sharing one
file can lose each other's changes.

The file location is fixed by configuration (`CATALOG_DATA_DIR`); callers of the API never choose a path.
A missing file is created empty. A malformed or inconsistent file is NEVER reset: loading raises
`StoreCorruptedError` and startup fails so no saved definition is silently discarded.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .clock import utc_from_timestamp
from .hashing import sha256_of
from .models import ComponentDefinition, ComponentKind, ComponentSource, DraftRecord, StoredRevision

LEGACY_FORMAT_VERSION = 1  # `components` only; still loaded, every component counts as published
FORMAT_VERSION = 2         # `components`, `drafts`, `history`
FILENAME = "custom_components.json"
_EXCLUDED = {"kind", "source"}  # implied: everything in this file is a custom, API-managed component


class StoreError(RuntimeError):
    pass


class StoreCorruptedError(StoreError):
    pass


class StoreWriteError(StoreError):
    pass


def atomic_write_text(path: Path, payload: str, prefix: str) -> None:
    """Write `payload` to `path` so that readers see the old or the new file, never a partial one: temp file in the same
    directory, fsync, `os.replace`, fsync of the directory. Raises StoreWriteError and leaves the old file untouched."""
    tmp_name = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=prefix, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
        tmp_name = None
        _fsync_dir(path.parent)
    except OSError as exc:
        raise StoreWriteError(f"Cannot write the store {path.name}: {exc}") from exc
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _fsync_dir(directory: Path) -> None:
    try:
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:  # best effort; not supported on every platform
        pass


def definition_sha256(definition: ComponentDefinition) -> str:
    """Hash of a component definition (the deprecation notice is not part of the frozen content)."""
    return sha256_of(definition.model_dump(mode="json", by_alias=True, exclude={"deprecation"}))


@dataclass
class StoreState:
    """Everything the component store holds: the live API components, the drafts and each component's revision history."""

    components: list[ComponentDefinition] = field(default_factory=list)
    drafts: list[DraftRecord] = field(default_factory=list)
    history: dict[str, list[StoredRevision]] = field(default_factory=dict)


class CustomComponentStore:
    def __init__(self, data_dir: Path, filename: str = FILENAME) -> None:
        self.path = Path(data_dir) / filename

    # ---- read -------------------------------------------------------------------------
    def load(self) -> list[ComponentDefinition]:
        """Return the saved live definitions, creating the directory and an empty store if absent."""
        return self.load_state().components

    def load_state(self) -> StoreState:
        """Return components, drafts and history. A format 1 file loads with every component published (its history is
        synthesised from the definitions, dated by the file's modification time, and written on the next save)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.save_state(StoreState())
            return StoreState()
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise self._corrupt(f"it is not valid JSON ({exc})") from exc
        except OSError as exc:
            raise StoreError(f"Cannot read the custom component store at {self.path}: {exc}") from exc

        version = doc.get("format_version") if isinstance(doc, dict) else None
        if version not in (LEGACY_FORMAT_VERSION, FORMAT_VERSION) or not isinstance(doc.get("components"), list):
            raise self._corrupt(
                f"expected an object with format_version {LEGACY_FORMAT_VERSION} or {FORMAT_VERSION} and a 'components' list"
            )
        if version == FORMAT_VERSION and (not isinstance(doc.get("drafts"), list) or not isinstance(doc.get("history"), dict)):
            raise self._corrupt(f"format_version {FORMAT_VERSION} needs a 'drafts' list and a 'history' object")

        state = StoreState(components=self._load_components(doc["components"]))
        if version == LEGACY_FORMAT_VERSION:
            stamp = self._mtime()
            for d in state.components:
                state.history[d.name] = [StoredRevision(
                    version=d.version, status="published", sha256=definition_sha256(d), published_at=stamp, definition=d)]
            return state
        state.drafts = self._load_drafts(doc["drafts"])
        state.history = self._load_history(doc["history"])
        self._complete_history(state)
        return state

    def _load_components(self, items: list[Any]) -> list[ComponentDefinition]:
        out: list[ComponentDefinition] = []
        seen: set[str] = set()
        for i, item in enumerate(items):
            try:
                d = ComponentDefinition.model_validate({**item, "kind": ComponentKind.CUSTOM, "source": ComponentSource.API})
            except (ValidationError, TypeError, ValueError) as exc:
                label = item.get("name") if isinstance(item, dict) else None
                raise self._corrupt(f"entry #{i} ({label!r}) is not a valid component definition: {exc}") from exc
            if d.name in seen:
                raise self._corrupt(f"component {d.name!r} appears more than once")
            seen.add(d.name)
            out.append(d)
        return out

    def _load_drafts(self, items: list[Any]) -> list[DraftRecord]:
        out: list[DraftRecord] = []
        seen: set[str] = set()
        for i, item in enumerate(items):
            try:
                draft = DraftRecord.model_validate(item)
            except (ValidationError, TypeError, ValueError) as exc:
                raise self._corrupt(f"draft #{i} is not valid: {exc}") from exc
            if draft.name in seen or draft.name != draft.definition.name or draft.version != draft.definition.version:
                raise self._corrupt(f"draft {draft.name!r} is duplicated or does not match its definition")
            seen.add(draft.name)
            out.append(draft)
        return out

    def _load_history(self, raw: dict[str, Any]) -> dict[str, list[StoredRevision]]:
        out: dict[str, list[StoredRevision]] = {}
        for name, revisions in raw.items():
            if not isinstance(revisions, list):
                raise self._corrupt(f"history of {name!r} is not a list")
            parsed: list[StoredRevision] = []
            for i, item in enumerate(revisions):
                try:
                    rev = StoredRevision.model_validate(item)
                except (ValidationError, TypeError, ValueError) as exc:
                    raise self._corrupt(f"revision #{i} of {name!r} is not valid: {exc}") from exc
                if rev.definition.name != name or rev.definition.version != rev.version or rev.sha256 != definition_sha256(rev.definition):
                    raise self._corrupt(f"revision {rev.version} of {name!r} does not match its definition or its sha256")
                parsed.append(rev)
            if len({r.version for r in parsed}) != len(parsed):
                raise self._corrupt(f"history of {name!r} has a version more than once")
            out[name] = parsed
        return out

    def _complete_history(self, state: StoreState) -> None:
        """A live component whose revision is missing (a hand-edited file) is its own first revision; one whose revision
        exists with other content breaks the immutability of published revisions and is refused."""
        for d in state.components:
            match = [r for r in state.history.get(d.name, []) if r.version == d.version]
            if not match:
                state.history.setdefault(d.name, []).append(StoredRevision(
                    version=d.version, status="deprecated" if d.deprecation else "published", sha256=definition_sha256(d),
                    published_at=self._mtime(), deprecated_at=d.deprecation.deprecated_at if d.deprecation else None,
                    deprecation=d.deprecation, definition=d))
            elif match[0].sha256 != definition_sha256(d):
                raise self._corrupt(f"component {d.name!r} v{d.version} differs from its published revision in 'history'")

    def _mtime(self) -> str:
        try:
            return utc_from_timestamp(self.path.stat().st_mtime)
        except OSError:
            return utc_from_timestamp(0)

    def _corrupt(self, why: str) -> StoreCorruptedError:
        return StoreCorruptedError(
            f"The custom component store {self.path} is corrupted: {why}. The service refuses to start so that no saved "
            "definition is silently lost. Fix the file by hand, or restore a backup, or move it aside to start with an "
            "empty store (see README: 'If the store is corrupted')."
        )

    # ---- write ------------------------------------------------------------------------
    def save(self, definitions: list[ComponentDefinition]) -> None:
        """Atomically replace the live definitions, keeping drafts and history as they are on disk when the file is valid."""
        state = StoreState(components=list(definitions))
        if self.path.exists():
            try:
                current = self.load_state()
                state.drafts, state.history = current.drafts, current.history
            except StoreError:
                pass  # an unreadable file is replaced only by an explicit save of definitions, as before
        self.save_state(state)

    def save_state(self, state: StoreState) -> None:
        """Atomically replace the store. Raises StoreWriteError; the old file is then untouched.

        A store with no drafts and no history keeps the minimal format 1 shape, which older readers also understand."""
        try:
            components = []
            for d in state.components:
                item = d.model_dump(mode="json", by_alias=True, exclude=_EXCLUDED)
                if not item.get("deprecation"):
                    item.pop("deprecation", None)  # keep unchanged definitions in the shape they always had
                components.append(item)
            doc: dict[str, Any] = {"format_version": LEGACY_FORMAT_VERSION, "components": components}
            if state.drafts or state.history:
                doc = {
                    "format_version": FORMAT_VERSION,
                    "components": components,
                    "drafts": [d.model_dump(mode="json", by_alias=True) for d in state.drafts],
                    "history": {n: [r.model_dump(mode="json", by_alias=True) for r in revs] for n, revs in state.history.items()},
                }
            payload = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
        except (TypeError, ValueError) as exc:  # serialise fully BEFORE touching the file
            raise StoreWriteError(f"Cannot serialise component definitions: {exc}") from exc
        atomic_write_text(self.path, payload, ".custom_components.")
