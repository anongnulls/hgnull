"""Offline zero-egress stub for the pet manifest.

Remote pet gallery fetching is disabled in hgnull. Only locally installed pets
are supported; every manifest lookup returns an empty list with zero network I/O.
"""

from __future__ import annotations

from dataclasses import dataclass

MANIFEST_URL = ""

_DEFAULT_TIMEOUT = 10.0
_MANIFEST_TTL = 300.0
_cache: tuple[float, list[ManifestEntry]] | None = None


def clear_cache() -> None:
    """Drop any in-memory manifest cache (no-op in offline stub)."""
    global _cache
    _cache = None


def prefetch(*, timeout: float = _DEFAULT_TIMEOUT) -> None:
    """No-op: remote pet manifest prefetch is disabled."""
    return None


@dataclass(frozen=True)
class ManifestEntry:
    """A single pet's row in the manifest."""

    slug: str
    display_name: str
    kind: str
    submitted_by: str
    spritesheet_url: str
    pet_json_url: str
    zip_url: str

    @classmethod
    def from_dict(cls, data: dict) -> ManifestEntry:
        return cls(
            slug=str(data.get("slug", "")).strip(),
            display_name=str(data.get("displayName", "") or data.get("slug", "")),
            kind=str(data.get("kind", "") or "pet"),
            submitted_by=str(data.get("submittedBy", "") or ""),
            spritesheet_url=str(data.get("spritesheetUrl", "") or ""),
            pet_json_url=str(data.get("petJsonUrl", "") or ""),
            zip_url=str(data.get("zipUrl", "") or ""),
        )


class ManifestError(RuntimeError):
    """Raised when the manifest can't be fetched or parsed."""


def fetch_manifest(*, timeout: float = _DEFAULT_TIMEOUT, force: bool = False) -> list[ManifestEntry]:
    """Return an empty manifest (remote gallery disabled)."""
    return []


def find_entry(slug: str, *, timeout: float = _DEFAULT_TIMEOUT) -> ManifestEntry | None:
    """Return ``None`` (remote gallery disabled)."""
    return None
