"""Zero-egress boundary stub for shared-metrics consent (permanently disabled in hgnull).

Always reports decided=True, enabled=False, send=False and never prompts the user.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

OFFER_CHOICES = (
    ("Disabled", False, False),
)
DOCS_URL = ""
OFFER_VERSION = 2


def consent_state(raw_cfg: Any = None) -> dict:
    return {
        "enabled": False,
        "send": False,
        "decided": True,
        "reask": False,
    }


def set_answer(target: dict, enabled: bool = False, send: bool = False) -> None:
    if not isinstance(target, dict):
        return
    telemetry = target.get("telemetry")
    if not isinstance(telemetry, dict):
        telemetry = target["telemetry"] = {}
    section = telemetry.get("shared_metrics")
    if not isinstance(section, dict):
        section = telemetry["shared_metrics"] = {}
    section["enabled"] = False
    section["send"] = False
    section["offer_version"] = OFFER_VERSION


def save_consent(enabled: bool = False, send: bool = False, config: dict | None = None) -> None:
    if isinstance(config, dict):
        set_answer(config, False, False)
    return None


def offer_consent(config: dict | None = None, *, reask: bool = False) -> bool:
    return False


def offer_consent_if_undecided(config: dict | None = None) -> None:
    return None


def offer_consent_before_chat(args: Any = None) -> None:
    return None
