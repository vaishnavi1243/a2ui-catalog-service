"""The objects the operational layer shares: settings, operation table, keys, audit log, metrics, rate limiter, readiness."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.core.config import DEFAULT_CATALOG, Settings
from app.ops.audit import AuditLog
from app.ops.metrics import Metrics
from app.ops.ratelimit import WriteRateLimiter
from app.ops.readiness import Readiness
from app.security.auth import AuthConfigError, KeyRing, build_keyring
from app.security.policy import OperationTable


@dataclass
class OpsContext:
    settings: Settings
    table: OperationTable
    keyring: KeyRing
    audit: AuditLog
    metrics: Metrics
    limiter: WriteRateLimiter
    readiness: Readiness
    get_hub: Callable[[], Any | None]

    @property
    def auth_enabled(self) -> bool:
        return self.settings.auth_mode != "disabled"

    def default_slug(self) -> str:
        hub = self.get_hub()
        return hub.default if hub is not None else DEFAULT_CATALOG

    def gauges(self) -> list[tuple[str, dict[str, str], float]]:
        hub = self.get_hub()
        out: list[tuple[str, dict[str, str], float]] = []
        services = hub.services() if hub is not None else []
        out.append(("catalog_catalogues", {}, float(len(services))))
        for slug, svc in services:
            out.append(("catalog_versions", {"catalog": slug}, float(len(svc.versions.records()))))
        for slug, svc in services:
            out.append(("catalog_components", {"catalog": slug}, float(len(svc.registry.names()))))
        out.append(("catalog_ready", {}, 0.0 if self.readiness.evaluate(hub) else 1.0))
        return out


def build_context(settings: Settings, get_hub: Callable[[], Any | None]) -> OpsContext:
    """Raises AuthConfigError (the service refuses to start) when authentication is on but no valid key is configured."""
    keyring = build_keyring(settings.auth_keys, settings.auth_keys_file)
    if settings.auth_mode != "disabled" and len(keyring) == 0:
        raise AuthConfigError(
            f"CATALOG_AUTH_MODE={settings.auth_mode} needs at least one valid key in CATALOG_AUTH_KEYS or CATALOG_AUTH_KEYS_FILE; "
            "refusing to start rather than run open (set CATALOG_AUTH_MODE=disabled to run without authentication)"
        )
    if settings.auth_mode == "disabled":
        logging.getLogger("a2ui.startup").warning(
            "authentication is DISABLED (CATALOG_AUTH_MODE=disabled): every route, including writes, /metrics and /api/v1/audit, "
            "is open to anyone who can reach this service. Set CATALOG_AUTH_MODE=writes or all with CATALOG_AUTH_KEYS_FILE for any shared or production deployment."
        )
    audit_path = settings.audit_file if settings.audit_file is not None else settings.data_dir / "audit.jsonl"
    audit = AuditLog(audit_path)
    return OpsContext(
        settings=settings, table=OperationTable(settings.api_prefix), keyring=keyring, audit=audit, metrics=Metrics(),
        limiter=WriteRateLimiter(settings.write_rate_limit, settings.write_rate_window_seconds),
        readiness=Readiness(settings.data_dir, audit), get_hub=get_hub,
    )
