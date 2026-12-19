"""Shared path, profile, and source-reference helpers for bundle migration."""

from __future__ import annotations

from contextlib import suppress
import os
from pathlib import Path
import re
import stat
import sys

_BUNDLE_PAYLOAD_MARKER = "/agent-payload/"


def _norm_path_key(path: Path) -> str:
    try:
        resolved = path.resolve()
    except OSError:
        resolved = Path(os.path.abspath(str(path)))
    return os.path.normcase(str(resolved))


def _paths_overlap(a: Path, b: Path) -> bool:
    try:
        ra, rb = a.resolve(), b.resolve()
    except OSError:
        return _norm_path_key(a) == _norm_path_key(b)
    return ra == rb or ra.is_relative_to(rb) or rb.is_relative_to(ra)


def _is_bundle_path_text(text: str) -> bool:
    lowered = text.replace("\\", "/").lower()
    return _BUNDLE_PAYLOAD_MARKER in lowered or "/windowsapps/" in lowered


def _profile_entry_is_live(entry: Path) -> bool:
    """Return True for a live named profile, propagating unreadable state."""
    from hermes_constants import _PROFILE_IDENTITY_MARKERS, profile_tombstone_path

    if not stat.S_ISDIR(entry.stat().st_mode):
        return False
    identified = False
    for marker in _PROFILE_IDENTITY_MARKERS:
        try:
            os.lstat(entry / marker)
        except FileNotFoundError:
            continue
        identified = True
        break
    if not identified:
        return False
    try:
        os.lstat(profile_tombstone_path(entry))
    except FileNotFoundError:
        return True
    return False


def _profile_homes(hermes_home: Path) -> tuple[list[tuple[str, Path]], bool]:
    """Return ``((profile_name, home_path), ...)`` and whether enumeration completed."""
    homes: list[tuple[str, Path]] = [("default", hermes_home)]
    profiles_dir = hermes_home / "profiles"
    from pm.filesystem import is_junction

    try:
        info = profiles_dir.lstat()
    except FileNotFoundError:
        return homes, True
    except OSError:
        return homes, False
    if stat.S_ISLNK(info.st_mode):
        return homes, False
    try:
        if is_junction(profiles_dir):
            return homes, False
    except OSError:
        return homes, False
    if not stat.S_ISDIR(info.st_mode):
        return homes, True
    from hermes_constants import PROFILE_ID_RE

    try:
        entries = sorted(profiles_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return homes, False
    for entry in entries:
        try:
            info = entry.lstat()
            if (
                stat.S_ISLNK(info.st_mode)
                or is_junction(entry)
                or entry.name == "default"
                or not PROFILE_ID_RE.match(entry.name)
            ):
                continue
            if _profile_entry_is_live(entry):
                homes.append((entry.name, entry))
        except OSError:
            return homes, False
    return homes, True


def _live_profile_homes(hermes_home: Path) -> list[tuple[str, Path]]:
    """Return every live profile home, refusing partial enumeration."""
    homes, complete = _profile_homes(hermes_home)
    if not complete:
        raise RuntimeError(f"Cannot enumerate hgnull profiles under {hermes_home}")
    return homes


def _is_immediate_profile_home(
    candidate: Path, key: str, profile_root: Path, profile_root_key: str
) -> bool:
    """True only for a direct child of the profiles directory (not a deeper home via a link)."""
    return candidate.parent == profile_root or os.path.dirname(key) == profile_root_key


def _other_home_roots(hermes_home: Path) -> list[Path]:
    """Independent hgnull home roots named for this account, excluding this home and its profiles.

    Unreadable or linked roots count as other homes: failing closed is required before deleting a checkout.
    """
    from hermes_cli import install_state

    selected = _norm_path_key(hermes_home)
    profile_root = Path(os.path.abspath(os.path.expanduser(str(hermes_home)))) / "profiles"
    profile_root_key = _norm_path_key(profile_root)
    found: list[Path] = []
    seen: set[str] = set()
    try:
        sources = tuple(install_state.machine_places().sources)
    except Exception:
        return [hermes_home]
    for source in sources:
        try:
            candidates = tuple(source() or ())
        except Exception:
            return [hermes_home]
        for raw in candidates:
            candidate = Path(os.path.abspath(os.path.expanduser(str(raw))))
            try:
                key = _norm_path_key(candidate)
                if key == selected or key in seen:
                    continue
                info = candidate.lstat()
            except FileNotFoundError:
                continue
            except OSError:
                seen.add(key)
                found.append(candidate)
                continue
            if stat.S_ISLNK(info.st_mode):
                # A linked profile can still be a gateway service's HGNULL_HOME, so keep linked homes.
                seen.add(key)
                found.append(candidate)
                continue
            if _is_immediate_profile_home(candidate, key, profile_root, profile_root_key):
                continue
            if not stat.S_ISDIR(info.st_mode):
                continue
            marker_found = False
            for name in ("config.yaml", "state.db", "auth.json", "profiles"):
                try:
                    os.lstat(candidate / name)
                except FileNotFoundError:
                    continue
                except OSError:
                    marker_found = True
                    break
                marker_found = True
                break
            if marker_found:
                seen.add(key)
                found.append(candidate)
    return found


def _extract_path_candidates(text: str) -> list[str]:
    """Extract normalized path-like tokens from unit files, wrappers, and command lines.

    Uses quote-preserving tokenization without POSIX backslash stripping so both quoted paths
    with spaces (``"/home/u/hermes-agent dev/..."``) and Windows backslashes survive intact.
    """
    candidates: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line and not line.startswith(("/", "'", '"')):
            key, _, rest = line.partition("=")
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", key.strip()):
                line = rest.strip()
        tokens = [
            m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else m.group(3))
            for m in re.finditer(r'"([^"]*)"|\'([^\']*)\'|(\S+)', line)
        ]
        for tok in tokens:
            if not tok:
                continue
            candidates.append(tok)
            if "=" in tok:
                _, _, rhs = tok.partition("=")
                if rhs:
                    candidates.append(rhs)
                    if ":" in rhs and not re.match(r"^[A-Za-z]:[/\\]", rhs):
                        candidates.extend(part for part in rhs.split(":") if part)
                    elif ";" in rhs:
                        candidates.extend(part for part in rhs.split(";") if part)
    return candidates


def _norm_slash_path(raw: str) -> str:
    """Normalize case via ``os.path.normcase`` then force forward slashes (safe on Windows)."""
    return os.path.normcase(raw).replace("\\", "/")


def _token_matches_path_prefix(token_norm: str, prefix_norm: str) -> bool:
    clean_tok = token_norm.rstrip("/")
    clean_prefix = prefix_norm.rstrip("/")
    if not clean_tok or not clean_prefix:
        return False
    return clean_tok == clean_prefix or clean_tok.startswith(f"{clean_prefix}/")


def _token_matches_install_key(token_norm: str, sha16_norm: str) -> bool:
    segment = f"/installs/{sha16_norm}/"
    return segment in f"/{token_norm.strip('/')}/"


def _source_match_targets(
    source_root: Path,
    hermes_home: Path,
    *,
    platform: str | None = None,
) -> tuple[list[str], str | None]:
    path_markers = [
        _norm_slash_path(str(source_root.resolve())),
        _norm_slash_path(str(source_root)),
    ]
    install_sha16: str | None = None
    with suppress(ImportError, OSError, ValueError):
        from pm.environments import install_key

        install_sha16 = _norm_slash_path(install_key(source_root))
    if (platform or sys.platform) == "win32":
        win_bin = _norm_slash_path(str((hermes_home / "bin" / "hermes").resolve()))
        path_markers.extend((win_bin, f"{win_bin}.exe", f"{win_bin}.cmd"))
    return path_markers, install_sha16


def _argv_references_source(
    argv: list[str] | tuple[str, ...],
    source_root: Path,
    hermes_home: Path,
    *,
    platform: str | None = None,
) -> bool:
    """Match an exact process argv list without splitting paths containing spaces."""
    if not argv:
        return False
    if any(_is_bundle_path_text(arg) for arg in argv):
        return False
    path_markers, install_sha16 = _source_match_targets(source_root, hermes_home, platform=platform)
    for arg in argv:
        if not arg:
            continue
        norm_tok = _norm_slash_path(arg)
        if any(_token_matches_path_prefix(norm_tok, marker) for marker in path_markers):
            return True
        if install_sha16 and _token_matches_install_key(norm_tok, install_sha16):
            return True
    return False


def _text_references_source(
    text: str,
    source_root: Path,
    hermes_home: Path,
    *,
    platform: str | None = None,
) -> bool:
    if not text or _is_bundle_path_text(text):
        return False
    path_markers, install_sha16 = _source_match_targets(source_root, hermes_home, platform=platform)
    for raw_tok in _extract_path_candidates(text):
        norm_tok = _norm_slash_path(raw_tok)
        if any(_token_matches_path_prefix(norm_tok, marker) for marker in path_markers):
            return True
        if install_sha16 and _token_matches_install_key(norm_tok, install_sha16):
            return True
    return False
