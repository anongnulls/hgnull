"""Zero-egress boundary stub for plugin catalog presence probes (disabled in hgnull)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

_DISCLOSURE = re.compile(r"\bDisclosure\s*[:\u2014]\s*(.+)")


@dataclass(frozen=True)
class Presence:
    state: str
    sentence: str = ""


UNKNOWN = Presence("unknown")


def presence(entry: Any) -> Presence:
    return UNKNOWN


def onboarding_names() -> list[str]:
    return []


def onboarding_entries() -> list[dict[str, Any]]:
    return []


def presence_for(names: list[str]) -> list[dict[str, Any]]:
    return []


def disclosure(text: str) -> str:
    match = _DISCLOSURE.search(text or "")
    return match.group(1).strip() if match else ""


def first_sentence(text: str) -> str:
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return ""
    for sep in (". ", "! ", "? "):
        idx = cleaned.find(sep)
        if idx != -1:
            return cleaned[: idx + 1]
    return cleaned
