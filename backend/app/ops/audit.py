"""Append-only audit log of write attempts (JSON Lines).

One JSON object per line. Every append is a single `os.write` of the complete line (O_APPEND) followed by `fsync`, under a
lock, so concurrent requests never interleave bytes and an acknowledged record survives a crash. The file is never
rewritten by the service; rotate it with an external tool (docs/operations.md).

Recovery rules
* A crash can leave a final line without its newline. The next append starts on a fresh line, so a torn line never glues
  itself to a good record.
* A line that is not a JSON object (a torn or hand-edited line) is skipped when reading and counted in `corrupt_lines`; the
  file is never repaired or truncated.

Record fields: `ts` (UTC, ms, `Z`), `request_id`, `actor` {`name`, `role`} (never the key), `client`, `method`, `path`,
`action`, `catalog`, `target` {`name`, `version`}, `outcome` (`pending` | `success` | `denied` | `conflict` | `error`),
`status` (null while pending), `content_sha256` (hash of the produced content when the API reports one) and
`request_sha256` (hash of the request body bytes, when there was a body).
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

OUTCOMES = ("pending", "success", "denied", "conflict", "error")
MAX_LIST_LIMIT = 1000
_CORRUPT_SAMPLE = 20


class AuditUnavailableError(RuntimeError):
    """The audit record could not be written durably."""


def now_ms() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def normalize_since(value: datetime) -> str:
    """Render a query timestamp in the log's own fixed-width format so string comparison orders correctly."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def outcome_of(status: int) -> str:
    if status < 300:
        return "success"
    if status in (401, 403, 413, 429):
        return "denied"
    if status == 409:
        return "conflict"
    return "error"


@dataclass
class AuditPage:
    records: list[dict[str, Any]] = field(default_factory=list)
    next_cursor: str | None = None
    corrupt_lines: int = 0
    corrupt_line_numbers: list[int] = field(default_factory=list)


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    # ---- write ----------------------------------------------------------------------
    def append(self, record: dict[str, Any]) -> None:
        """Durably append one record. Raises AuditUnavailableError (the file is left as it was)."""
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        data = line.encode("utf-8")
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
                try:
                    if os.fstat(fd).st_size > 0 and not self._ends_with_newline():
                        data = b"\n" + data  # a previous crash left a torn line: start a new one
                    written = os.write(fd, data)
                    if written != len(data):
                        raise OSError(f"short write ({written} of {len(data)} bytes)")
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError as exc:
                raise AuditUnavailableError(f"audit log {self.path.name} is not writable: {exc.__class__.__name__}") from exc

    def _ends_with_newline(self) -> bool:
        with open(self.path, "rb") as fh:
            fh.seek(-1, os.SEEK_END)
            return fh.read(1) == b"\n"

    # ---- health ---------------------------------------------------------------------
    def writable(self) -> tuple[bool, str]:
        """Can the next append succeed? Checks permissions only; never creates or modifies a file."""
        target = self.path
        if target.exists():
            if not target.is_file():
                return False, "the audit path is not a regular file"
            return (os.access(target, os.W_OK), "the audit file is not writable")
        ancestor = target.parent
        while not ancestor.exists() and ancestor != ancestor.parent:
            ancestor = ancestor.parent
        if not ancestor.is_dir():
            return False, "the audit directory cannot be created"
        return (os.access(ancestor, os.W_OK | os.X_OK), "the audit directory is not writable")

    # ---- read -----------------------------------------------------------------------
    def read(
        self, *, catalog: str | None = None, actor: str | None = None, outcome: str | None = None,
        action: str | None = None, since: str | None = None, limit: int = 100, cursor: int = 0,
    ) -> AuditPage:
        """Records in file order (oldest first) after line number `cursor`. `next_cursor` is the line number to pass to get
        the following page, or None at the end of the file."""
        page = AuditPage()
        if not self.path.exists():
            return page
        try:
            handle = open(self.path, "rb")
        except OSError as exc:
            raise AuditUnavailableError(f"audit log {self.path.name} cannot be read: {exc.__class__.__name__}") from exc
        with handle:
            last_line = cursor
            for number, raw in enumerate(handle, start=1):
                if number <= cursor:
                    continue
                last_line = number
                try:
                    record = json.loads(raw)
                    if not isinstance(record, dict):
                        raise ValueError("not an object")
                except (ValueError, UnicodeDecodeError):
                    page.corrupt_lines += 1
                    if len(page.corrupt_line_numbers) < _CORRUPT_SAMPLE:
                        page.corrupt_line_numbers.append(number)
                    continue
                if not self._matches(record, catalog, actor, outcome, action, since):
                    continue
                if len(page.records) >= limit:
                    page.next_cursor = str(last_line - 1)
                    return page
                page.records.append(record)
        return page

    @staticmethod
    def _matches(record: dict[str, Any], catalog: str | None, actor: str | None, outcome: str | None, action: str | None, since: str | None) -> bool:
        if catalog is not None and record.get("catalog") != catalog:
            return False
        if actor is not None and (record.get("actor") or {}).get("name") != actor:
            return False
        if outcome is not None and record.get("outcome") != outcome:
            return False
        if action is not None and record.get("action") != action:
            return False
        if since is not None and str(record.get("ts", "")) < since:
            return False
        return True
