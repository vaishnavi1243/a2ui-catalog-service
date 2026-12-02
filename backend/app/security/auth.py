"""API-key authentication and roles (SPR 2).

Keys are configured as a JSON object (`CATALOG_AUTH_KEYS`, or a file named by `CATALOG_AUTH_KEYS_FILE`):

    {"<key or sha256 digest>": {"name": "ci-publisher", "role": "publisher"}}

An entry's key is a SHA-256 digest when it is written `sha256:<64 hex>` or is exactly 64 hex characters; anything else is a
plaintext key (at least `MIN_KEY_LENGTH` characters) that is hashed at load time. Only digests are kept in memory. A
presented key is hashed and compared against every stored digest with `hmac.compare_digest` (no early exit), and a key is
never logged, audited or echoed in an error: `Principal` carries the configured name and the role only.

Roles are cumulative: reader < author < publisher < admin.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger("a2ui.auth")

ROLES: tuple[str, ...] = ("reader", "author", "publisher", "admin")
ROLE_RANK = {role: rank for rank, role in enumerate(ROLES)}
MIN_KEY_LENGTH = 16
ANONYMOUS_ROLE = "anonymous"  # actor role in the audit log when authentication is disabled or the route is open
_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._@:\-]{0,63}$")
_DIGEST_PATTERN = re.compile(r"^(?:sha256:)?([0-9a-fA-F]{64})$")


class AuthConfigError(ValueError):
    """The authentication configuration is unusable. Startup is refused (fail closed)."""


@dataclass(frozen=True)
class Principal:
    name: str
    role: str

    def allows(self, required: str) -> bool:
        return ROLE_RANK.get(self.role, -1) >= ROLE_RANK[required]


ANONYMOUS = Principal("anonymous", ANONYMOUS_ROLE)


def digest_of(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


class KeyRing:
    """Digest -> principal. Never exposes a key; `repr` shows counts only."""

    def __init__(self, entries: dict[str, Principal] | None = None) -> None:
        self._entries: dict[str, Principal] = dict(entries or {})

    def __len__(self) -> int:
        return len(self._entries)

    def __repr__(self) -> str:
        return f"KeyRing(keys={len(self._entries)})"

    def roles(self) -> set[str]:
        return {p.role for p in self._entries.values()}

    def authenticate(self, key: str) -> Principal | None:
        presented = digest_of(key).encode("ascii")
        found: Principal | None = None
        for stored, principal in self._entries.items():  # no early exit: the time does not depend on which key matched
            if hmac.compare_digest(presented, stored.encode("ascii")):
                found = principal
        return found


def _entry(index: int, raw_key: Any, value: Any) -> tuple[str, Principal]:
    where = f"auth key entry #{index + 1}"
    if not isinstance(raw_key, str) or not raw_key:
        raise AuthConfigError(f"{where}: the key must be a non-empty string")
    if not isinstance(value, dict) or set(value) != {"name", "role"}:
        raise AuthConfigError(f"{where}: the value must be an object with exactly 'name' and 'role'")
    name, role = value["name"], value["role"]
    if not isinstance(name, str) or not _NAME_PATTERN.match(name):
        raise AuthConfigError(f"{where}: 'name' must be 1-64 characters of letters, digits, space and ._@:-")
    if role not in ROLE_RANK:
        raise AuthConfigError(f"{where} ({name!r}): 'role' must be one of {', '.join(ROLES)}")
    match = _DIGEST_PATTERN.match(raw_key)
    if match:
        digest = match.group(1).lower()
    else:
        if len(raw_key) < MIN_KEY_LENGTH:
            raise AuthConfigError(f"{where} ({name!r}): a plaintext key needs at least {MIN_KEY_LENGTH} characters (or give its sha256 digest)")
        digest = digest_of(raw_key)
    return digest, Principal(name, role)


def parse_keys(raw: str, source: str) -> dict[str, Principal]:
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AuthConfigError(f"{source} is not valid JSON ({exc.msg} at line {exc.lineno} column {exc.colno})") from None
    if not isinstance(doc, dict):
        raise AuthConfigError(f"{source} must be a JSON object mapping each key (or sha256 digest) to {{\"name\", \"role\"}}")
    entries: dict[str, Principal] = {}
    for index, (raw_key, value) in enumerate(doc.items()):
        digest, principal = _entry(index, raw_key, value)
        if digest in entries:
            raise AuthConfigError(f"{source}: the same key is configured twice ({entries[digest].name!r} and {principal.name!r})")
        entries[digest] = principal
    return entries


def build_keyring(keys_json: str | None, keys_file: Path | None) -> KeyRing:
    entries: dict[str, Principal] = {}
    if keys_json is not None and keys_json.strip():
        entries.update(parse_keys(keys_json, "CATALOG_AUTH_KEYS"))
    if keys_file is not None:
        path = Path(keys_file)
        try:
            mode = path.stat().st_mode
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise AuthConfigError(f"CATALOG_AUTH_KEYS_FILE {path} cannot be read: {exc.__class__.__name__}") from None
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            logger.warning("auth keys file %s is accessible to group/others; restrict it (chmod 600)", path)
        for digest, principal in parse_keys(text, f"CATALOG_AUTH_KEYS_FILE {path}").items():
            if digest in entries:
                raise AuthConfigError(f"the same key is configured in CATALOG_AUTH_KEYS and CATALOG_AUTH_KEYS_FILE ({principal.name!r})")
            entries[digest] = principal
    return KeyRing(entries)


def extract_key(headers: Any) -> str | None:
    """`Authorization: Bearer <key>` first, then `X-API-Key`. `headers` is a case-insensitive mapping."""
    authorization = headers.get("authorization")
    if authorization:
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            return value.strip()
    api_key = headers.get("x-api-key")
    if api_key and api_key.strip():
        return api_key.strip()
    return None
