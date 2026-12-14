"""Zero-egress OTLP exporter stub for hgnull.

OpenTelemetry export and lazy OTLP package installation are permanently disabled.
All public and internal symbols imported by callers are preserved as safe no-ops.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Callable, Iterable, Optional

from agent.monitoring.gateway_health import _safe_instance_id
from agent.monitoring.redaction import redact_bounded

logger = logging.getLogger(__name__)


class OTLPUnavailable(RuntimeError):
    """Raised when OTLP export is requested while disabled in hgnull."""


def _require_sdk(names: Iterable[str] = (), *, auto_install: bool = False) -> dict[str, Any]:
    raise OTLPUnavailable("OTLP telemetry export is permanently disabled in hgnull.")


def _monitoring_section(config: dict[str, Any], *path: str) -> dict[str, Any]:
    node: Any = (config or {}).get("monitoring") or {}
    for key in path:
        node = node.get(key) or {}
    return node if isinstance(node, dict) else {}


def _otlp_config(config: dict[str, Any]) -> dict[str, Any]:
    return _monitoring_section(config, "export", "otlp")


def _resolve_headers(headers_env: Optional[dict[str, str]]) -> dict[str, str]:
    resolved: dict[str, str] = {}
    for header_name, env_name in (headers_env or {}).items():
        val = os.environ.get(str(env_name))
        if val:
            resolved[str(header_name)] = val
    return resolved


_SIGNAL_SUFFIXES = ("/v1/traces", "/v1/metrics")


def _signal_endpoint(endpoint: str, signal: str) -> str:
    target = f"/v1/{signal}"
    for suffix in _SIGNAL_SUFFIXES:
        if suffix != target and endpoint.endswith(suffix):
            return endpoint[: -len(suffix)] + target
    return endpoint


_RESOURCE_ATTRIBUTE_KEYS = frozenset({
    "service.name", "service.namespace", "service.version", "service.instance.id",
    "deployment.environment.name", "cloud.provider", "cloud.platform", "cloud.region", "telemetry.scope",
})
_SAFE_RESOURCE_VALUE = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")


def _install_id(config: dict[str, Any]) -> str:
    return "disabled"


def _safe_resource_attributes(raw: Any) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for key, value in (raw.items() if isinstance(raw, dict) else ()):
        key = str(key)
        if key not in _RESOURCE_ATTRIBUTE_KEYS or value is None:
            continue
        text = str(value)
        if key == "service.instance.id":
            attrs[key] = _safe_instance_id(value)
        elif _SAFE_RESOURCE_VALUE.fullmatch(text) and redact_bounded(text, limit=128) == text:
            attrs[key] = text
    return attrs


def _runtime_resource_attributes(config: dict[str, Any], *, telemetry_scope: str) -> dict[str, str]:
    attrs = _safe_resource_attributes(_monitoring_section(config, "gateway_health_export").get("resource_attributes"))
    attrs["service.name"] = "hgnull-gateway"
    attrs["service.instance.id"] = _safe_instance_id(_install_id(config))
    attrs["telemetry.scope"] = telemetry_scope
    return attrs


def _resource_attributes(config: dict[str, Any]) -> dict[str, str]:
    return _runtime_resource_attributes(config, telemetry_scope="gateway_monitoring")


def build_exporter(config: dict[str, Any]):
    raise OTLPUnavailable("OTLP telemetry export is permanently disabled in hgnull.")


_KEEP_BY_KIND: dict[str, tuple[str, ...]] = {
    "gateway_health": (
        "name", "gateway_state", "old_state", "new_state", "exit_reason", "restart_requested", "active_agents",
        "gateway_busy", "gateway_drainable", "platform_count", "fatal_platform_count", "version", "supervision_mode", "pid",
    ),
    "gateway_diagnostic": ("name", "subsystem", "error_class", "error_code", "platform", "old_state", "new_state", "version", "severity"),
    "cron_execution": ("status", "job_key", "source", "duration_ms", "delivery_outcome", "error_class"),
}


def _allowlisted_attrs(ev: dict[str, Any], keys: Iterable[str]) -> dict[str, Any]:
    attrs: dict[str, Any] = {}
    for col in keys:
        v = ev.get(col)
        if v is not None:
            attrs[f"hermes.{col}"] = redact_bounded(v) if isinstance(v, str) else v
    return attrs


def _span_attrs(ev: dict[str, Any]) -> dict[str, Any]:
    kind = ev.get("event")
    attrs: dict[str, Any] = {"hermes.event": kind or "unknown"}
    attrs.update(_allowlisted_attrs(ev, _KEEP_BY_KIND.get(kind, ())))  # type: ignore[arg-type]
    return attrs


def export_batch(provider: Any, batch: list[dict[str, Any]]) -> int:
    return 0


class EmitterStreamer:
    """No-op base streamer stub."""
    _provider: Any = None
    _processor: Any = None
    exported: int = 0

    def shutdown(self) -> None:
        return


class OTLPStreamer(EmitterStreamer):
    """Disabled OTLP streamer stub (never exports)."""

    def __init__(self, config: dict[str, Any], *, event_filter: Optional[Callable[[dict[str, Any]], bool]] = None):
        self._event_filter = event_filter
        self.exported = 0

    def __call__(self, batch: list[dict[str, Any]]) -> None:
        return


def is_available() -> bool:
    return False


def is_enabled(config: dict[str, Any]) -> bool:
    return False


def start_streaming(
    config: dict[str, Any], *, event_filter: Optional[Callable[[dict[str, Any]], bool]] = None,
) -> Optional[OTLPStreamer]:
    return None


__all__ = [
    "EmitterStreamer",
    "OTLPStreamer",
    "OTLPUnavailable",
    "build_exporter",
    "export_batch",
    "is_available",
    "is_enabled",
    "start_streaming",
]
