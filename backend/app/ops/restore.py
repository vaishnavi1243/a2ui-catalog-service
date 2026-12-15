"""Restore published catalogue versions into a data directory, with verification.

Published versions are state, not code (docs/operations.md section 8): a new environment starts with none, and a consumer
pinned to an older version gets 404 until its record is restored. This tool merges the records of a backed-up
`catalog_versions.<slug>.json` into the target data directory:

* the source file is loaded through the normal store loader, so a hand-edited document (hash mismatch), a duplicate
  version or a malformed file is refused before anything is written;
* a version the target already holds with the same sha256 is left alone (the run is idempotent);
* a version the target holds with a different sha256 is a conflict: nothing is written and the exit status is 1;
* a source whose documents belong to another catalogue than `--slug` is refused;
* the merged store is written atomically, so a failure leaves the old file untouched.

Run it with the service STOPPED (the stores are single-instance files). A running service keeps its versions in memory and
rewrites the whole file on its next publish or deprecation, which would silently drop what this tool added.

    python -m app.ops.restore --from /backup/catalog_versions.arka.json --slug arka [--data-dir DIR] [--dry-run]

Exit status: 0 done (or nothing to do), 1 refused (conflict, corrupt or mismatched source), 2 usage error.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from app.catalog.semver import SemVer
from app.catalog.store import StoreError
from app.catalog.versions import CatalogVersionRecord, CatalogVersionStore

SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class RestoreRefused(Exception):
    """The restore was refused; nothing was written."""


@dataclass
class RestoreResult:
    added: list[str] = field(default_factory=list)
    already_present: list[str] = field(default_factory=list)
    status_differs: list[str] = field(default_factory=list)  # same content, different published/deprecated status: the target's is kept
    written: bool = False


def _slug_of(record: CatalogVersionRecord) -> str | None:
    catalog = (record.document.get("x-catalogService") or {}).get("catalog")
    slug = catalog.get("slug") if isinstance(catalog, dict) else None
    return slug if isinstance(slug, str) else None


def restore_versions(source: Path, data_dir: Path, slug: str, *, dry_run: bool = False) -> RestoreResult:
    """Merge the versions in `source` into `data_dir`'s store for `slug`. Raises RestoreRefused; never writes on refusal."""
    if not SLUG_PATTERN.match(slug):
        raise RestoreRefused(f"{slug!r} is not a catalogue slug (lowercase letters, digits and hyphens)")
    source = Path(source)
    if not source.is_file():
        raise RestoreRefused(f"the source file {source} does not exist")

    source_store = CatalogVersionStore(source.parent, slug)
    source_store.path = source
    try:
        offered = source_store.load()
    except StoreError as exc:
        raise RestoreRefused(f"the source is not a valid version store: {exc}") from exc
    if not offered:
        raise RestoreRefused(f"the source {source} holds no versions")

    target_store = CatalogVersionStore(Path(data_dir), slug)
    try:
        existing = target_store.load()
    except StoreError as exc:
        raise RestoreRefused(f"the target store {target_store.path} is not valid, so it was not touched: {exc}") from exc
    held = {record.version: record for record in existing}

    # A catalogue id can embed the version (ARKA's does), so identity is the slug each frozen document records about itself.
    foreign = sorted({_slug_of(record) or "(none)" for record in offered if _slug_of(record) != slug})
    if foreign:
        raise RestoreRefused(f"the source holds versions of catalogue {foreign}, not {slug!r}; use the matching --slug")

    conflicts = [
        f"{record.version}: target {held[record.version].sha256[:12]}..., source {record.sha256[:12]}..."
        for record in offered
        if record.version in held and held[record.version].sha256 != record.sha256
    ]
    if conflicts:
        raise RestoreRefused("these versions exist in the target with different content (a published version is immutable): " + "; ".join(conflicts))

    result = RestoreResult(
        added=[record.version for record in offered if record.version not in held],
        already_present=[record.version for record in offered if record.version in held],
    )
    result.status_differs = [
        record.version for record in offered if record.version in held and held[record.version].status != record.status
    ]
    if result.added and not dry_run:
        merged: list[CatalogVersionRecord] = [*existing, *(record for record in offered if record.version not in held)]
        merged.sort(key=lambda record: SemVer.parse(record.version))
        try:
            target_store.save(merged)
        except StoreError as exc:
            raise RestoreRefused(f"the target store could not be written; it is unchanged: {exc}") from exc
        result.written = True
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ops.restore", description="Restore published catalogue versions with verification.")
    parser.add_argument("--from", dest="source", required=True, type=Path, help="a backed-up catalog_versions.<slug>.json")
    parser.add_argument("--slug", required=True, help="the catalogue the versions belong to, e.g. arka")
    parser.add_argument("--data-dir", type=Path, default=None, help="target data directory (default: CATALOG_DATA_DIR)")
    parser.add_argument("--dry-run", action="store_true", help="verify and report; write nothing")
    args = parser.parse_args(argv)

    data_dir = args.data_dir
    if data_dir is None:
        from app.core.config import settings  # imported late: only needed when no directory is given

        data_dir = settings.data_dir
    try:
        result = restore_versions(args.source, data_dir, args.slug, dry_run=args.dry_run)
    except RestoreRefused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    verb = "would add" if args.dry_run else "added"
    print(f"{verb}: {', '.join(result.added) or 'none'}; already present: {', '.join(result.already_present) or 'none'}")
    if result.status_differs:
        print(f"note: the target's status was kept for {', '.join(result.status_differs)} (the backup records a different one)")
    if result.written:
        print(f"wrote {CatalogVersionStore(Path(data_dir), args.slug).path}")
        print("make sure no service is running on this data directory: a running service would overwrite the file on its next write")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
