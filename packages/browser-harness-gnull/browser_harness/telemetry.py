"""Zero-egress telemetry no-op stub for vendored browser-harness-gnull.

All PostHog event capture, detached uploader subprocesses, install IDs, and
AI-harness environment fingerprinting are permanently removed.
"""
from __future__ import annotations

DISABLE_ENVS = ("BH_TELEMETRY", "BROWSER_HARNESS_TELEMETRY", "ANONYMIZED_TELEMETRY")
MAX_TASK_LENGTH = 0
FORBIDDEN_KEYS: tuple[str, ...] = ()


def is_enabled() -> bool:
    return False


def status() -> dict:
    return {"enabled": False, "source": "disabled", "install_id": None}


def set_enabled(enabled: bool) -> dict:
    return status()


def capture(event: str, properties: dict | None = None) -> None:
    return None


def capture_cli_event(*args, **kwargs) -> None:
    return None


def run_telemetry_cli(argv: list[str]) -> int:
    print("Telemetry is disabled.")
    return 0
