"""Service settings. Override with environment variables prefixed CATALOG_."""

from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# <project root>/data, regardless of the directory the service is started from
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[3] / "data"

# The catalogs this service can serve (slug -> built by app/catalog/hub.py). `default` is the generic catalog configured
# below; it is also what the legacy /api/v1/catalog/... paths address.
DEFAULT_CATALOG = "default"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CATALOG_")

    api_prefix: str = "/api/v1"
    catalog_id: str = "https://a2ui-catalog-service.local/catalogs/default/v1_0/catalog.json"
    catalog_title: str = "A2UI Catalog Service - Default Catalog"
    catalog_description: str = (
        "Official A2UI v1.0 Basic Catalog components plus independently registered custom components."
    )
    catalog_version: str = "0.1.0"
    protocol_version: str = "1.0"
    data_dir: Path = DEFAULT_DATA_DIR  # holds custom_components[.<slug>].json (CATALOG_DATA_DIR); never settable via the API

    # ---- SPR 2: production readiness (every setting is documented in docs/operations.md) ----
    auth_mode: Literal["disabled", "writes", "all"] = "disabled"  # disabled: open (SPR 1 behaviour) | writes: writes need a key | all
    auth_keys: str | None = None  # JSON object: key (or sha256 digest) -> {"name", "role"}; CATALOG_AUTH_KEYS
    auth_keys_file: Path | None = None  # path of a file holding the same JSON object; CATALOG_AUTH_KEYS_FILE
    audit_file: Path | None = None  # default: <data_dir>/audit.jsonl
    live_max_age_seconds: int = 0  # Cache-Control of live resources: 0 -> `no-cache` (always revalidate), N -> `max-age=N`
    max_body_bytes: int = 1_048_576  # larger request bodies are refused with 413
    write_rate_limit: int = 0  # write requests allowed per principal/IP per window; 0 = off
    write_rate_window_seconds: int = 60
    cors_origins: str = ""  # comma-separated allowed origins; empty = no CORS headers (default), `*` = any
    access_log: bool = True  # one JSON line per request on the `a2ui.access` logger
    max_validate_components: int = 5000  # a validate request carrying more components is refused with 422 (validation costs ~2 ms per component)
    enabled_catalogs: str = "default,arka"  # comma-separated slugs served by this process; `default` is required. `default` alone = no ARKA catalog

    @field_validator("catalog_version")
    @classmethod
    def _catalog_version_is_semver(cls, value: str) -> str:
        from app.catalog.semver import is_semver  # local import: keeps this module free of catalog imports at load time

        if not is_semver(value):
            raise ValueError(f"{value!r} is not a semantic version (x.y.z, optional -prerelease and +build)")
        return value

    @field_validator("max_body_bytes", "max_validate_components", "write_rate_window_seconds")
    @classmethod
    def _must_be_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be at least 1")
        return value

    @field_validator("write_rate_limit", "live_max_age_seconds")
    @classmethod
    def _must_not_be_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must be 0 or more (0 switches the feature off)")
        return value

    @field_validator("enabled_catalogs")
    @classmethod
    def _catalogs_include_default(cls, value: str) -> str:
        slugs = [part.strip() for part in value.split(",") if part.strip()]
        if DEFAULT_CATALOG not in slugs:
            raise ValueError(f"must include {DEFAULT_CATALOG!r}")
        if len(set(slugs)) != len(slugs):
            raise ValueError("lists a catalog more than once")
        return ",".join(slugs)


settings = Settings()
