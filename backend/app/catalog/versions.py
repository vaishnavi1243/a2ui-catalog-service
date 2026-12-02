"""Immutable, hash-identified versions of a catalogue.

A published version freezes the catalogue document served at that moment, together with the component definitions behind
it, under a SemVer. Published versions are append-only: there is no update and no delete of a snapshot; the only change
a version ever undergoes is being marked deprecated, and that notice is kept beside the snapshot, never inside it, so the
hash does not change. The hash is `sha256_of(document)` (see `hashing.py`) and is never stored inside the document.

The store is `data/catalog_versions.<slug>.json` (format_version 1), written atomically. A malformed file, a hash that
does not match its document or a duplicate version makes loading raise `StoreCorruptedError`: nothing is silently reset.
Nothing here depends on which catalogue it is: identity comes from the document that is frozen.
"""

from __future__ import annotations

import copy
import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .clock import utc_now
from .hashing import sha256_of
from .models import ComponentDefinition
from .registry import ComponentRegistry
from .semver import SEMVER_PATTERN, SemVer
from .store import StoreCorruptedError, StoreError, StoreWriteError, atomic_write_text
from .validator import CatalogValidator

FORMAT_VERSION = 1
STORE_PREFIX = "catalog_versions"
EXTENSION_KEY = "x-catalogService"


class VersionDeprecation(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)
    deprecated_at: str


class CatalogVersionRecord(BaseModel):
    """One published catalogue version as stored. `document` is exactly what was served and hashed."""

    model_config = ConfigDict(extra="forbid")

    version: str = Field(pattern=SEMVER_PATTERN)
    status: Literal["published", "deprecated"] = "published"
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    published_at: str
    protocol_version: str
    catalog_id: str
    notes: str | None = None
    deprecation: VersionDeprecation | None = None
    document: dict[str, Any]
    definitions: list[ComponentDefinition] = Field(description="The component definitions behind `document`, for version-specific component routes.")


class CatalogVersionConflictError(Exception):
    """The version exists with a different hash."""

    def __init__(self, version: str, existing: str, offered: str) -> None:
        super().__init__(
            f"Catalogue version {version} is already published with sha256 {existing}; the current catalogue hashes to {offered}. "
            "A published version is immutable: publish the changes under a new version."
        )
        self.version, self.existing, self.offered = version, existing, offered


class UnknownCatalogVersionError(KeyError):
    pass


class VersionAlreadyDeprecatedError(Exception):
    pass


class CatalogVersionStore:
    """The file behind one catalogue's versions."""

    def __init__(self, data_dir: Path, slug: str) -> None:
        self.path = Path(data_dir) / f"{STORE_PREFIX}.{slug}.json"

    def load(self) -> list[CatalogVersionRecord]:
        """A missing file is an empty store (it is created by the first publish)."""
        if not self.path.exists():
            return []
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise self._corrupt(f"it is not valid JSON ({exc})") from exc
        except OSError as exc:
            raise StoreError(f"Cannot read the catalogue version store at {self.path}: {exc}") from exc
        if not isinstance(doc, dict) or doc.get("format_version") != FORMAT_VERSION or not isinstance(doc.get("versions"), list):
            raise self._corrupt(f"expected an object with format_version {FORMAT_VERSION} and a 'versions' list")
        out: list[CatalogVersionRecord] = []
        seen: set[str] = set()
        for i, item in enumerate(doc["versions"]):
            try:
                record = CatalogVersionRecord.model_validate(item)
            except (ValidationError, TypeError, ValueError) as exc:
                label = item.get("version") if isinstance(item, dict) else None
                raise self._corrupt(f"entry #{i} ({label!r}) is not a valid version record: {exc}") from exc
            if record.version in seen:
                raise self._corrupt(f"version {record.version!r} appears more than once")
            if sha256_of(record.document) != record.sha256:
                raise self._corrupt(f"version {record.version!r}: the stored document does not match its sha256 (the snapshot was altered)")
            if (record.document.get(EXTENSION_KEY) or {}).get("catalogVersion") != record.version:
                raise self._corrupt(f"version {record.version!r}: the document's catalogVersion differs from the record's version")
            seen.add(record.version)
            out.append(record)
        return out

    def save(self, records: list[CatalogVersionRecord]) -> None:
        """Atomically replace the file. Raises StoreWriteError; the old file is then untouched."""
        try:
            payload = json.dumps(
                {"format_version": FORMAT_VERSION, "versions": [r.model_dump(mode="json", by_alias=True) for r in records]},
                indent=2, ensure_ascii=False,
            ) + "\n"
        except (TypeError, ValueError) as exc:
            raise StoreWriteError(f"Cannot serialise catalogue versions: {exc}") from exc
        atomic_write_text(self.path, payload, f".{STORE_PREFIX}.")

    def _corrupt(self, why: str) -> StoreCorruptedError:
        return StoreCorruptedError(
            f"The catalogue version store {self.path} is corrupted: {why}. The service refuses to start so that no published "
            "version is silently lost or altered. Restore the file from a backup; published versions are never regenerated."
        )


@dataclass
class FrozenCatalog:
    """A published version made queryable: its registry and validator, built once on first use."""

    record: CatalogVersionRecord
    registry: ComponentRegistry
    validator: CatalogValidator


@dataclass
class CatalogVersions:
    """All published versions of one catalogue. Thread-safe; `store=None` keeps them in memory only."""

    store: CatalogVersionStore | None = None
    _records: dict[str, CatalogVersionRecord] = field(default_factory=dict)
    _frozen: dict[str, FrozenCatalog] = field(default_factory=dict)
    _lock: threading.RLock = field(default_factory=threading.RLock)

    @classmethod
    def load(cls, store: CatalogVersionStore) -> CatalogVersions:
        versions = cls(store)
        for record in store.load():
            versions._records[record.version] = record
        return versions

    # ---- read ---------------------------------------------------------------------------
    def records(self) -> list[CatalogVersionRecord]:
        """Every version, SemVer ascending."""
        with self._lock:
            return sorted(self._records.values(), key=lambda r: SemVer.parse(r.version))

    def latest(self) -> str | None:
        """The highest SemVer among versions that are not deprecated."""
        live = [r for r in self.records() if r.status == "published"]
        return live[-1].version if live else None

    def get(self, version: str) -> CatalogVersionRecord:
        with self._lock:
            try:
                return self._records[version]
            except KeyError:
                raise UnknownCatalogVersionError(version) from None

    def frozen(self, version: str) -> FrozenCatalog:
        with self._lock:
            record = self.get(version)
            if version not in self._frozen:
                registry = ComponentRegistry()
                registry.register_many([copy.deepcopy(d) for d in record.definitions])
                self._frozen[version] = FrozenCatalog(record, registry, CatalogValidator(record.document))
            frozen = self._frozen[version]
            frozen.record = record  # deprecation replaces the record; the snapshot content never changes
            return frozen

    # ---- write --------------------------------------------------------------------------
    def publish(
        self, version: str, document: dict[str, Any], definitions: list[ComponentDefinition], notes: str | None
    ) -> tuple[CatalogVersionRecord, bool]:
        """Freeze `document` as `version`. Returns (record, created). Same version and hash: the existing record, created=False.
        Raises CatalogVersionConflictError (same version, other hash) or StoreError (nothing changed)."""
        snapshot = copy.deepcopy(document)
        snapshot[EXTENSION_KEY]["catalogVersion"] = version
        digest = sha256_of(snapshot)
        with self._lock:
            existing = self._records.get(version)
            if existing is not None:
                if existing.sha256 == digest:
                    return existing, False
                raise CatalogVersionConflictError(version, existing.sha256, digest)
            record = CatalogVersionRecord(
                version=version, sha256=digest, published_at=utc_now(), protocol_version=snapshot["protocolVersion"],
                catalog_id=snapshot["catalogId"], notes=notes, document=snapshot,
                definitions=[copy.deepcopy(d) for d in definitions],
            )
            self._persist([*self._records.values(), record])
            self._records[version] = record
            return record, True

    def deprecate(self, version: str, reason: str) -> CatalogVersionRecord:
        """Mark a version deprecated. The snapshot and its hash are untouched. Raises UnknownCatalogVersionError,
        VersionAlreadyDeprecatedError or StoreError (nothing changed)."""
        with self._lock:
            record = self.get(version)
            if record.status == "deprecated":
                raise VersionAlreadyDeprecatedError(version)
            updated = record.model_copy(update={"status": "deprecated", "deprecation": VersionDeprecation(reason=reason, deprecated_at=utc_now())})
            self._persist([updated if r.version == version else r for r in self._records.values()])
            self._records[version] = updated
            return updated

    def _persist(self, records: list[CatalogVersionRecord]) -> None:
        if self.store is not None:
            self.store.save(records)
