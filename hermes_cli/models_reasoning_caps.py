"""Model capability metadata index for OpenRouter-schema ``/v1/models`` catalogs.

Provides tri-state reasoning capability verdicts and image-modality lookup backed
by per-source cache slots exposed on ``hermes_cli.models`` and a local JSON disk
mirror keyed by catalog URL.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("hermes_cli.models")

Caps = dict[str, Optional[dict[str, Any]]]

_DISK_TTL_SECONDS = 24 * 3600
_FAILURE_COOLDOWN_SECONDS = 60.0
_OPENROUTER_MODELS_ENDPOINT = "https://openrouter.ai/api/v1/models"
_OPENROUTER_CATALOG_URL = _OPENROUTER_MODELS_ENDPOINT

_PROFILE_ENDPOINT_TRACKER: dict[str, str] = {}
_PROFILE_VISION_LOCKS: dict[str, threading.Lock] = {}
_PROFILE_VISION_LOCKS_MUTEX = threading.Lock()


def _models_facade():
    from hermes_cli import models
    return models


def _normalize_effort_list(raw: Any) -> Optional[list[str]]:
    if not isinstance(raw, list):
        return None
    seen: dict[str, None] = {}
    for entry in raw:
        cleaned = str(entry).strip().lower()
        if cleaned:
            seen[cleaned] = None
    return list(seen.keys())


def parse_openrouter_reasoning_capabilities(item: Any) -> Optional[dict[str, Any]]:
    """Extract normalized reasoning support metadata from one ``/v1/models`` item.

    Returns:
      - ``None`` when the entry is malformed or omits ``supported_parameters``.
      - ``{"supports_reasoning": False}`` when the entry lists parameters without ``"reasoning"``.
      - ``{"supports_reasoning": True, "supported_efforts": ..., "mandatory": bool}`` otherwise.
    """
    if not isinstance(item, dict):
        return None
    supported = item.get("supported_parameters")
    if not isinstance(supported, list):
        return None
    if "reasoning" not in supported:
        return {"supports_reasoning": False}
    meta = item.get("reasoning")
    meta_dict = meta if isinstance(meta, dict) else {}
    return {
        "supports_reasoning": True,
        "supported_efforts": _normalize_effort_list(meta_dict.get("supported_efforts")),
        "mandatory": meta_dict.get("mandatory") is True,
    }


def _extract_image_modality(item: Any) -> Optional[bool]:
    if not isinstance(item, dict):
        return None
    arch = item.get("architecture")
    if not isinstance(arch, dict):
        return None
    modalities = arch.get("input_modalities")
    if not isinstance(modalities, list):
        return None
    return "image" in modalities


def _reasoning_caps_disk_path() -> Path:
    from hermes_constants import get_hermes_home
    return get_hermes_home() / "cache" / "reasoning_caps.json"


def _read_disk_store() -> dict[str, Any]:
    from hermes_cli.models import _read_json_cache
    raw = _read_json_cache(_reasoning_caps_disk_path())
    return raw if isinstance(raw, dict) else {}


def _load_reasoning_caps_disk(url: str) -> tuple[Optional[Caps], float]:
    record = _read_disk_store().get(url)
    if not isinstance(record, dict):
        return None, 0.0
    table = record.get("caps")
    if not isinstance(table, dict) or not table:
        return None, 0.0
    try:
        recorded_ts = float(record.get("ts") or 0)
        age = max(0.0, time.time() - recorded_ts)
    except (TypeError, ValueError):
        age = float(_DISK_TTL_SECONDS)
    normalized: Caps = {str(k): v for k, v in table.items()}
    return normalized, age


def _save_reasoning_caps_disk(url: str, caps: Caps) -> None:
    from hermes_cli.models import _write_json_cache
    try:
        store = _read_disk_store()
        store[url] = {"ts": time.time(), "caps": caps}
        _write_json_cache(_reasoning_caps_disk_path(), store, indent=0, separators=(",", ":"))
    except Exception as exc:
        logger.debug("Failed to persist reasoning capability mirror: %s", exc)


def _seed_reasoning_caps(url: str, items: Any) -> Optional[Caps]:
    """Index a ``/v1/models`` ``data`` list into a capability map and mirror it to disk."""
    if not isinstance(items, list):
        return None
    indexed: Caps = {}
    for entry in items:
        if not isinstance(entry, dict):
            continue
        model_id = str(entry.get("id") or "").strip()
        if not model_id:
            continue
        cap_rec = parse_openrouter_reasoning_capabilities(entry)
        has_image = _extract_image_modality(entry)
        if has_image is not None:
            merged = dict(cap_rec) if isinstance(cap_rec, dict) else {}
            merged["supports_vision"] = has_image
            cap_rec = merged
        indexed[model_id] = cap_rec
    if not indexed:
        return None
    _save_reasoning_caps_disk(url, indexed)
    return indexed


def _download_catalog(url: str, timeout: float) -> Optional[Caps]:
    from hermes_cli.version_info import hermes_user_agent
    facade = _models_facade()
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": hermes_user_agent()},
    )
    try:
        with facade._urlopen_model_catalog_request(request, timeout=timeout) as response:
            body = json.loads(response.read().decode())
    except Exception:
        return None
    if not isinstance(body, dict):
        return None
    return _seed_reasoning_caps(url, body.get("data"))


def _spawn_background_refresh(job: Callable[[], Any]) -> None:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    ctx = contextvars.copy_context()
    threading.Thread(
        target=ctx.run,
        args=(job,),
        name="reasoning-caps-warm",
        daemon=True,
    ).start()


@dataclass(frozen=True)
class _CatalogSlotSpec:
    cache_attr: str
    failed_attr: str
    disk_flag_attr: str
    warm_flag_attr: str
    resolve_url: Callable[[], str]
    vision_flag_attr: str = ""
    scoped_per_profile: bool = False

    def _attr_for(self, key: str) -> str:
        mapping = {
            "cache": self.cache_attr,
            "failed_at": self.failed_attr,
            "disk_checked": self.disk_flag_attr,
            "warm_started": self.warm_flag_attr,
            "vision_refreshed": self.vision_flag_attr,
        }
        return mapping[key]

    def read(self, key: str) -> Any:
        attr = self._attr_for(key)
        if not self.scoped_per_profile:
            return getattr(_models_facade(), attr)
        from hermes_cli.models_profile_cache import profile_slot_get
        default = False if key in ("disk_checked", "warm_started", "vision_refreshed") else None
        return profile_slot_get(_models_facade(), attr, default)

    def write(self, key: str, value: Any) -> None:
        attr = self._attr_for(key)
        if not self.scoped_per_profile:
            setattr(_models_facade(), attr, value)
            return
        from hermes_cli.models_profile_cache import profile_slot_set
        profile_slot_set(_models_facade(), attr, value)


def _hydrate_from_disk(spec: _CatalogSlotSpec) -> Optional[Caps]:
    cached = spec.read("cache")
    if cached is not None:
        return cached
    if not spec.read("disk_checked"):
        spec.write("disk_checked", True)
        disk_caps, _ = _load_reasoning_caps_disk(spec.resolve_url())
        spec.write("cache", disk_caps)
        return disk_caps
    return None


def _fetch_into_slots(spec: _CatalogSlotSpec, timeout: float = 6.0, *, force: bool = False) -> Optional[Caps]:
    existing = spec.read("cache")
    if existing is not None and not force:
        return existing
    last_failure = spec.read("failed_at")
    if last_failure is not None and (time.monotonic() - last_failure) < _FAILURE_COOLDOWN_SECONDS:
        return None
    fresh = _download_catalog(spec.resolve_url(), timeout)
    if fresh is None:
        spec.write("failed_at", time.monotonic())
        return None
    spec.write("cache", fresh)
    return fresh


def _lookup_reasoning_caps(
    spec: _CatalogSlotSpec,
    model_id: Optional[str],
    *,
    timeout: float,
    allow_fetch: bool,
) -> Optional[dict[str, Any]]:
    normalized_id = str(model_id or "").strip()
    if not normalized_id:
        return None
    table = _hydrate_from_disk(spec)
    if table is None and allow_fetch:
        table = _fetch_into_slots(spec, timeout=timeout)
    if table is None:
        return None
    entry = table.get(normalized_id)
    if isinstance(entry, dict) and "supports_reasoning" in entry:
        return entry
    return None


def _warm_catalog_async(spec: _CatalogSlotSpec) -> None:
    if spec.read("warm_started") or _hydrate_from_disk(spec) is not None:
        return
    spec.write("warm_started", True)
    _spawn_background_refresh(lambda: _fetch_into_slots(spec, force=True))


def nous_catalog_url() -> str:
    """Resolve the active endpoint URL from local profile settings without network calls."""
    from hermes_cli.auth import _nous_inference_env_override
    from hermes_cli.models_pricing import _DEFAULT_NOUS_INFERENCE_BASE, get_cached_nous_inference_base_url

    base = _nous_inference_env_override() or get_cached_nous_inference_base_url() or _DEFAULT_NOUS_INFERENCE_BASE
    return f"{base.rstrip('/').removesuffix('/v1')}/v1/models"


_OPENROUTER_SPEC = _CatalogSlotSpec(
    cache_attr="_openrouter_reasoning_caps_cache",
    failed_attr="_openrouter_reasoning_caps_failed_at",
    disk_flag_attr="_openrouter_caps_disk_checked",
    warm_flag_attr="_openrouter_caps_warm_started",
    resolve_url=lambda: _OPENROUTER_MODELS_ENDPOINT,
)

_NOUS_SPEC = _CatalogSlotSpec(
    cache_attr="_nous_reasoning_caps_cache",
    failed_attr="_nous_reasoning_caps_failed_at",
    disk_flag_attr="_nous_caps_disk_checked",
    warm_flag_attr="_nous_caps_warm_started",
    resolve_url=nous_catalog_url,
    vision_flag_attr="_nous_caps_vision_refreshed",
    scoped_per_profile=True,
)


def _catalog_has_vision_entries(table: Caps) -> bool:
    return any(isinstance(val, dict) and "supports_vision" in val for val in table.values())


def _vision_lock_for_profile() -> threading.Lock:
    from hermes_constants import hermes_home_key
    key = hermes_home_key()
    with _PROFILE_VISION_LOCKS_MUTEX:
        lock = _PROFILE_VISION_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PROFILE_VISION_LOCKS[key] = lock
        return lock


def _invalidate_if_endpoint_changed(spec: _CatalogSlotSpec) -> None:
    from hermes_constants import hermes_home_key
    current_url = spec.resolve_url()
    home_key = hermes_home_key()
    prev_url = _PROFILE_ENDPOINT_TRACKER.setdefault(home_key, current_url)
    if prev_url == current_url:
        return
    spec.write("cache", None)
    spec.write("failed_at", None)
    spec.write("disk_checked", False)
    spec.write("vision_refreshed", False)
    _PROFILE_ENDPOINT_TRACKER[home_key] = current_url


def openrouter_model_reasoning_capabilities(
    model_id: Optional[str],
    *,
    timeout: float = 6.0,
    allow_fetch: bool = False,
) -> Optional[dict[str, Any]]:
    """Return cached (or optionally fetched) OpenRouter reasoning metadata for *model_id*."""
    return _lookup_reasoning_caps(_OPENROUTER_SPEC, model_id, timeout=timeout, allow_fetch=allow_fetch)


def nous_model_reasoning_capabilities(
    model_id: Optional[str],
    *,
    timeout: float = 6.0,
    allow_fetch: bool = False,
) -> Optional[dict[str, Any]]:
    """Return cached (or optionally fetched) Portal reasoning metadata for *model_id*."""
    return _lookup_reasoning_caps(_NOUS_SPEC, model_id, timeout=timeout, allow_fetch=allow_fetch)


def nous_model_supports_vision(
    model_id: Optional[str],
    *,
    timeout: float = 6.0,
    allow_fetch: bool = False,
) -> Optional[bool]:
    """Return tri-state image-input support for *model_id* from the Portal catalog."""
    normalized_id = str(model_id or "").strip()
    if not normalized_id:
        return None
    _invalidate_if_endpoint_changed(_NOUS_SPEC)
    if allow_fetch and not _NOUS_SPEC.read("vision_refreshed"):
        table = _NOUS_SPEC.read("cache")
        if table is None or not _catalog_has_vision_entries(table):
            with _vision_lock_for_profile():
                table = _hydrate_from_disk(_NOUS_SPEC)
                if not _NOUS_SPEC.read("vision_refreshed") and (
                    table is None or not _catalog_has_vision_entries(table)
                ):
                    refreshed = _fetch_into_slots(_NOUS_SPEC, timeout=timeout, force=table is not None)
                    if refreshed is not None:
                        _NOUS_SPEC.write("vision_refreshed", True)
                        table = refreshed
    else:
        table = _hydrate_from_disk(_NOUS_SPEC)
    if table is None:
        return None
    entry = table.get(normalized_id)
    if not isinstance(entry, dict):
        return None
    verdict = entry.get("supports_vision")
    return verdict if isinstance(verdict, bool) else None


def refresh_reasoning_caps_async(provider: Optional[str]) -> None:
    """Trigger a background refresh of the capability index for *provider*."""
    key = str(provider or "").strip().lower()
    spec = _OPENROUTER_SPEC if key == "openrouter" else (
        _NOUS_SPEC if key in ("nous", "nous-portal", "nousresearch") else None
    )
    if spec is not None:
        _spawn_background_refresh(lambda: _fetch_into_slots(spec, force=True))


def warm_openrouter_reasoning_caps_async() -> None:
    """Warm the OpenRouter capability index in the background."""
    _warm_catalog_async(_OPENROUTER_SPEC)


def warm_nous_reasoning_caps_async() -> None:
    """Warm the Portal capability index in the background."""
    _warm_catalog_async(_NOUS_SPEC)
