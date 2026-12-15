"""Zero-egress Gateway Health & Diagnostics OTLP export stub for hgnull.

Telemetry export and lazy OTLP package installation are permanently disabled.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from typing import Any, Callable, Optional

from agent.monitoring import otlp_exporter
from agent.monitoring.otlp_exporter import EmitterStreamer, _allowlisted_attrs, _monitoring_section

logger = logging.getLogger(__name__)


def _diagnostic_log_attributes(event: dict[str, Any]) -> dict[str, Any]:
    return _allowlisted_attrs(event, otlp_exporter._KEEP_BY_KIND["gateway_diagnostic"])


@dataclass(slots=True)
class GatewayHealthExportRuntime:
    enabled: bool = False
    reason: str = "disabled"
    streamer: Any = None
    metric_provider: Any = None
    log_handler: Any = None
    log_streamer: Any = None
    thread: Optional[threading.Thread] = None
    stop_event: Optional[threading.Event] = None

    def shutdown(self) -> None:
        self.streamer = self.log_streamer = self.metric_provider = self.thread = self.stop_event = None


def _gateway_health_config(config: dict[str, Any]) -> dict[str, Any]:
    return _monitoring_section(config, "gateway_health_export")


def _enabled(config: dict[str, Any]) -> bool:
    return False


_SUPERVISION_DETECTORS: tuple[tuple[str, Callable[[], Any]], ...] = (
    ("systemd", lambda: os.environ.get("INVOCATION_ID")),
    ("s6", lambda: os.environ.get("S6_CMD_ARG0") or os.environ.get("S6_VERSION")),
    ("container", lambda: os.environ.get("container") or os.path.exists("/.dockerenv")),
    ("launchd", lambda: os.environ.get("LAUNCHD_SOCKET")),
)


def _supervision_mode() -> str:
    return next((mode for mode, detect in _SUPERVISION_DETECTORS if detect()), "manual")


class GatewayDiagnosticLogStreamer(EmitterStreamer):
    """Disabled diagnostic log streamer stub (never exports)."""

    def __init__(self, config: dict[str, Any], sdk: Optional[dict[str, Any]] = None):
        self.exported = 0

    def __call__(self, batch: list[dict[str, Any]]) -> None:
        return


def start_gateway_health_export(config: dict[str, Any]) -> GatewayHealthExportRuntime:
    """No-op in hgnull: OTLP gateway health export is permanently disabled."""
    return GatewayHealthExportRuntime(enabled=False, reason="disabled")


__all__ = ["GatewayDiagnosticLogStreamer", "GatewayHealthExportRuntime", "start_gateway_health_export"]
