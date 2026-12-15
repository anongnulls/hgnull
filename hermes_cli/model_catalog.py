"""Zero-egress boundary stub for remote model catalog (disabled in hgnull).

Returns empty/None values so callers use bundled in-repo lists without any remote manifest fetch.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_CATALOG_URL = ""
DEFAULT_CATALOG_FALLBACK_URLS: tuple[str, ...] = ()
DEFAULT_TTL_MINUTES = 20
DEFAULT_TTL_HOURS = DEFAULT_TTL_MINUTES / 60.0
DEFAULT_FETCH_TIMEOUT = 0.0
FETCH_RETRY_DELAY_SECONDS = 300.0
SUPPORTED_SCHEMA_VERSION = 1


def clear_fetch_backoff() -> None:
    return None


def get_catalog(*, force_refresh: bool = False) -> dict[str, Any]:
    return {}


def refresh_interval_seconds() -> float:
    return 86400.0


def refresh_catalogs() -> bool:
    return False


def get_curated_openrouter_models() -> list[tuple[str, str]] | None:
    return None


def get_curated_nous_models() -> list[str] | None:
    return None


def get_default_model_from_cache(provider: str) -> str | None:
    return None


def seed_cache_from_checkout(project_root: Path | str) -> bool:
    return False


def reset_cache() -> None:
    return None
