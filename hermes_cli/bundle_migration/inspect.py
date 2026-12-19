"""Read-only assembly of managed source-install inspection for bundled Desktop migration."""

from __future__ import annotations

from pathlib import Path
import sys

from hermes_cli.bundle_migration.git_safety import assess_downgrade_risk, inspect_git_state
from hermes_cli.bundle_migration.launchers import (
    capture_pid_start_times,
    collect_live_work_units,
    find_running_source_gateway_pids,
    find_source_cli_shims,
    find_source_gui_leftovers,
    find_stale_install_keys,
    is_valid_source_checkout,
)
from hermes_cli.bundle_migration.models import SourceInstallInspection


def detect_source_root(
    hermes_home: Path,
    *,
    running_bundle_root: Path | None = None,
    explicit_source_root: Path | None = None,
    platform: str | None = None,
) -> tuple[Path | None, tuple[str, ...], tuple[Path, ...]]:
    """Inspect only the selected source or the profile's managed source location."""
    candidate = explicit_source_root if explicit_source_root is not None else hermes_home / "hgnull"
    if is_valid_source_checkout(candidate, hermes_home=hermes_home, running_bundle_root=running_bundle_root):
        reason = "explicit" if explicit_source_root is not None else "default-root"
        return candidate.resolve(), (reason,), ()
    return None, (), ()


def inspect_source_install(
    hermes_home: Path | None = None,
    *,
    explicit_source_root: Path | None = None,
    running_bundle_root: Path | None = None,
    running_app_path: Path | None = None,
    bundle_version: str | None = None,
    bundle_commit: str | None = None,
    bundle_commit_date: int | None = None,
    platform: str | None = None,
    git_cmd: str | None = None,
) -> SourceInstallInspection:
    """Read-only inspection of any managed source install (or dangling source shims) on this machine."""
    from hermes_cli._startup_fast import project_root_str
    from hermes_constants import get_hermes_home
    from hermes_cli.data_cleanup import _refuse_foreign_location

    home = _refuse_foreign_location(hermes_home or get_hermes_home(), Path(project_root_str()))
    bundle_root = (
        Path(running_bundle_root).expanduser().resolve()
        if running_bundle_root is not None
        else Path(project_root_str()).resolve()
    )
    plat = platform or sys.platform
    source_root, detected_via, dangling_shims = detect_source_root(
        home,
        running_bundle_root=bundle_root,
        explicit_source_root=explicit_source_root,
        platform=plat,
    )

    if source_root is None:
        risk = assess_downgrade_risk(
            None,
            home,
            source_git=None,
            bundle_version=bundle_version,
            bundle_commit=bundle_commit,
            bundle_commit_date=bundle_commit_date,
            git_cmd=git_cmd,
        )
        return SourceInstallInspection(
            found=False,
            source_root=None,
            detected_via=(),
            hermes_home=str(home),
            git=None,
            downgrade_risk=risk,
            running_gateway_pids=(),
            live_work_units=(),
            services=(),
            cli_shims=(),
            dangling_shims=tuple(str(p) for p in dangling_shims),
            gui_leftovers=(),
            stale_install_keys=(),
            can_delete_checkout=False,
            running_gateway_start_times=(),
            running_gateway_allowed_roots=(),
        )

    git_state = inspect_git_state(source_root, hermes_home=home, git_cmd=git_cmd)
    risk = assess_downgrade_risk(
        source_root,
        home,
        source_git=git_state,
        bundle_version=bundle_version,
        bundle_commit=bundle_commit,
        bundle_commit_date=bundle_commit_date,
        git_cmd=git_cmd,
    )
    # Source builds do not register OS services. A migration must never
    # enumerate or hand off services installed by another application.
    running_pids = tuple(find_running_source_gateway_pids(source_root, home, platform=plat))
    running_start_times = capture_pid_start_times(running_pids)
    live_units = tuple(collect_live_work_units(home)) if running_pids else ()
    cli_shims = tuple(str(p) for p in find_source_cli_shims(source_root, home, platform=plat))
    gui_leftovers = tuple(
        str(p)
        for p in find_source_gui_leftovers(
            source_root, home, running_app_path=running_app_path, platform=plat
        )
    )
    stale_keys = tuple(find_stale_install_keys(source_root, home))

    warnings: list[str] = []
    if risk.warning:
        warnings.append(risk.warning)
    if not git_state.safe_to_delete and git_state.keep_reasons:
        warnings.append(
            "Source checkout folder will be kept intact (" + ", ".join(git_state.keep_reasons) + ")."
        )
    if "shared_checkout" in git_state.keep_reasons:
        warnings.append(
            "Source checkout may be shared with another hgnull home; keeping it preserves their checkout-local executable."
        )

    return SourceInstallInspection(
        found=True,
        source_root=str(source_root),
        detected_via=detected_via,
        hermes_home=str(home),
        git=git_state,
        downgrade_risk=risk,
        running_gateway_pids=running_pids,
        live_work_units=live_units,
        services=(),
        cli_shims=cli_shims,
        dangling_shims=tuple(str(p) for p in dangling_shims),
        gui_leftovers=gui_leftovers,
        stale_install_keys=stale_keys,
        can_delete_checkout=git_state.safe_to_delete and not risk.reasons,
        warnings=tuple(warnings),
        running_gateway_start_times=running_start_times,
    )
