"""Zero-egress boundary stub for plugin update checks (offline in hgnull).

Never fetches remote feeds, never runs ``git ls-remote``, and never queries PyPI.
"""

from __future__ import annotations

import importlib.metadata
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from hermes_cli.plugins_provenance import Provenance, ProvenanceClass

_FETCH_TIMEOUT = 10.0
_MAX_FEED_BYTES = 1 * 1024 * 1024
_FULL_GIT_SHA_RE = re.compile(r"[0-9a-fA-F]{40}")


@dataclass
class CheckResult:
    name: str
    klass: str
    current: Optional[str] = None
    latest: Optional[str] = None
    update_available: Optional[bool] = None
    needs_fixing: Optional[str] = None
    min_hermes: Optional[str] = None
    reason: str = ""

    def to_json(self) -> dict:
        return {
            "name": self.name,
            "class": self.klass,
            "current": self.current,
            "latest": self.latest,
            "update_available": self.update_available,
            "needs_fixing": self.needs_fixing,
            "min_hermes": self.min_hermes,
            "reason": self.reason,
        }


def _read_manifest_field(plugin_dir: Path, key: str) -> Optional[str]:
    import hermes_yaml as yaml

    manifest = plugin_dir / "plugin.yaml"
    if not manifest.is_file():
        return None
    try:
        with manifest.open(encoding="utf-8-sig") as f:
            data = yaml.safe_load(f) or {}
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    value = data.get(key)
    return value.strip() if isinstance(value, str) and value.strip() else None


def check_local_provenance(prov: Provenance) -> CheckResult:
    """Check installed provenance locally without network I/O."""
    result = CheckResult(name=prov.name, klass=prov.klass.value)
    if prov.klass is ProvenanceClass.MANUAL:
        result.reason = "no provenance; not auto-updatable"
        return result
    if prov.klass is ProvenanceClass.DRIFT:
        result.reason = "provenance drift — reinstall locally if needed"
        return result
    if prov.klass is ProvenanceClass.SELF_CLONED:
        result.reason = f"local checkout at {os.path.realpath(prov.path)}"
        return result
    row = prov.row or {}
    result.current = row.get("revision") or None
    result.update_available = False
    result.reason = "remote plugin update checks are disabled in hgnull"
    return result


def held_for_newer_hermes(result: CheckResult) -> Optional[str]:
    if not result.min_hermes:
        return None
    try:
        from hermes_cli.plugins_manifest import requires_hermes_error, running_hermes_version

        if not requires_hermes_error({"requires_hermes": result.min_hermes}):
            return None
        return f"needs hgnull {result.min_hermes}; this is {running_hermes_version()}"
    except Exception:
        return None


def check_provenanced(
    prov: Provenance,
    *,
    fetch: Callable[[str], str] | None = None,
    ls_remote: Callable[[str], str] | None = None,
) -> CheckResult:
    return check_local_provenance(prov)


def parse_feed_yml(text: str) -> dict:
    import hermes_yaml as yaml

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid feed YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("feed must be a YAML mapping")
    version = data.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("feed missing 'version'")
    out: dict[str, Any] = {"version": version.strip()}
    for key in ("min_hermes", "notes_url"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            out[key] = value.strip()
    artifacts = data.get("artifacts")
    if isinstance(artifacts, dict):
        git = artifacts.get("git")
        if git is not None and not isinstance(git, str):
            raise ValueError("feed artifacts.git must be a string")
        out["artifacts"] = {
            k: v for k, v in artifacts.items() if isinstance(v, str)
        }
    return out


def https_update_url(url: object) -> Optional[str]:
    if not isinstance(url, str):
        return None
    raw = url.strip()
    if not raw:
        return None
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return None
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return None
    return raw


def default_fetch(url: str) -> str:
    raise RuntimeError("Remote plugin update fetches are disabled in hgnull.")


def default_ls_remote(source: str) -> str:
    raise RuntimeError("Remote plugin git ls-remote probes are disabled in hgnull.")


def check_pip_plugins(
    *,
    installed_version: Callable[[str], str] = importlib.metadata.version,
    pypi_latest: Optional[Callable[[str], Optional[str]]] = None,
    entry_points: Optional[list] = None,
) -> list[CheckResult]:
    return []


def run_checks(
    plugins_dir: Path,
    *,
    fetch: Optional[Callable[[str], str]] = None,
    ls_remote: Optional[Callable[[str], str]] = None,
    include_pip: bool = False,
    pip_installed_version: Callable[[str], str] = importlib.metadata.version,
    pip_pypi_latest: Optional[Callable[[str], Optional[str]]] = None,
    pip_entry_points: Optional[list] = None,
) -> list[CheckResult]:
    """Offline no-op: never queries PyPI, remote feeds, or git remotes."""
    return []
