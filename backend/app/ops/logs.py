"""Structured JSON access logging on the stdlib `a2ui.access` logger.

One line per request: no request or response bodies, no headers, no query string, never a key. `ensure_logging()` gives
the `a2ui` logger a stderr handler once (message only, since the message is already JSON); replace that handler to ship the
lines elsewhere. Child loggers: `a2ui.access`, `a2ui.auth`, `a2ui.audit`, `a2ui.ready`, `a2ui.error`.
"""

from __future__ import annotations

import json
import logging
import sys
from typing import Any

access_logger = logging.getLogger("a2ui.access")
error_logger = logging.getLogger("a2ui.error")
audit_logger = logging.getLogger("a2ui.audit")

_MARK = "_a2ui_default_handler"


def ensure_logging() -> None:
    root = logging.getLogger("a2ui")
    if any(getattr(h, _MARK, False) for h in root.handlers):
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(message)s"))
    setattr(handler, _MARK, True)
    root.addHandler(handler)
    if root.level == logging.NOTSET:
        root.setLevel(logging.INFO)
    root.propagate = False


def log_access(fields: dict[str, Any], quiet: bool) -> None:
    access_logger.log(logging.DEBUG if quiet else logging.INFO, json.dumps(fields, ensure_ascii=False, separators=(",", ":")))
