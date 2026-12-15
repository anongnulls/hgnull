"""Zero-egress boundary stub for passive/active source update checks (disabled in hgnull).

Always reports offline/disabled status regardless of ``passive=False`` or ``passive=True``,
with zero GitHub API calls and zero ``git ls-remote`` network calls.
"""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

UPDATE_AVAILABLE_NO_COUNT = -1
_GIT_TEXT_KW = {"text": True, "encoding": "utf-8", "errors": "replace"}


def source_git_env() -> dict[str, str]:
    """Keep read-only local Git probes in their explicit cwd, without lazy fetches."""
    from hermes_cli._subprocess_compat import NO_LAZY_FETCH_ENV, noninteractive_git_env

    env = noninteractive_git_env()
    for key in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_COMMON_DIR",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_SHALLOW_FILE",
        "GIT_NAMESPACE",
        "GIT_LITERAL_PATHSPECS",
        "GIT_GLOB_PATHSPECS",
        "GIT_NOGLOB_PATHSPECS",
        "GIT_ICASE_PATHSPECS",
    ):
        env.pop(key, None)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env.update(NO_LAZY_FETCH_ENV)
    return env


def _git_run(
    args: list[str],
    *,
    cwd: Optional[Path] = None,
    timeout: float = 5,
    text: bool = True,
    git: str = "git",
):
    """Read local Git state without prompts, network remotes, or inherited targeting."""
    if any(a in ("fetch", "pull", "push", "ls-remote", "clone") for a in args):
        return None
    from hermes_cli._subprocess_compat import _git_argv0_unusable, windows_hide_flags

    if _git_argv0_unusable([git], cwd=cwd):
        return None
    kwargs: dict = {
        "creationflags": windows_hide_flags(),
        "env": source_git_env(),
        "stdin": subprocess.DEVNULL,
    }
    try:
        return subprocess.run(
            [git, *args],
            capture_output=True,
            timeout=timeout,
            cwd=str(cwd) if cwd is not None else None,
            **(_GIT_TEXT_KW if text else {}),
            **kwargs,
            check=False,
        )
    except Exception:
        return None


def remote_git_run(
    argv: list[str], *, cwd=None, timeout: float = 10.0
) -> Optional[subprocess.CompletedProcess]:
    """Disabled in hgnull: never runs remote git probes."""
    return None


def _git_stdout(
    args: list[str], *, cwd: Path, timeout: int = 5, git: str = "git"
) -> Optional[str]:
    result = _git_run(args, cwd=cwd, timeout=timeout, git=git)
    if result is None or result.returncode != 0:
        return None
    return (result.stdout or "").strip()


def _git_ok(args: list[str], **kw) -> bool:
    result = _git_run(args, text=False, **kw)
    return result is not None and result.returncode == 0


def _git_count(args: list[str], *, cwd: Path) -> Optional[int]:
    result = _git_run(args, cwd=cwd)
    if result is not None and result.returncode == 0:
        try:
            return int((result.stdout or "").strip())
        except ValueError:
            return None
    return None


def _github_compare(
    current_rev: str, target_rev: str, repository: str = ""
) -> Optional[dict]:
    return None


def _github_compare_behind(
    current_rev: str, target_rev: str, repository: str = ""
) -> Optional[int]:
    return None


def _github_predates_runtime(
    repository: str, sha: str, cache_file: Path
) -> Optional[bool]:
    return None


def _request(url: str, accept: str = "application/vnd.github+json") -> str:
    raise RuntimeError("Update network requests are disabled in hgnull.")


def check_for_updates(
    *,
    install_root: Path | None = None,
    home: Path | None = None,
    branch: str | None = None,
    channel: str | None = None,
    cache_path: Path | None = None,
    branch_config_path: Path | None = None,
    force: bool = False,
    passive: bool = False,
    git: str = "git",
) -> dict:
    """Always returns an offline/disabled update status without network I/O."""
    from hermes_cli.config import get_project_root

    root = Path(install_root if install_root is not None else get_project_root()).resolve()
    return {
        "supported": False,
        "hermesRoot": str(root),
        "behind": None,
        "commits": [],
        "updateAvailable": False,
        "reason": "disabled",
        "message": "Automatic update checks are disabled in hgnull.",
    }


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-root", type=Path, required=False)
    parser.add_argument("--home", type=Path, required=False)
    parser.add_argument("--git", default="git")
    parser.add_argument("--branch")
    parser.add_argument("--channel")
    parser.add_argument("--cache-path", type=Path)
    parser.add_argument("--branch-config-path", type=Path)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--set-channel")
    args = parser.parse_args()
    result = check_for_updates(install_root=args.install_root, home=args.home)
    result["channelSelectable"] = False
    print(json.dumps(result))


if __name__ == "__main__":
    main()
