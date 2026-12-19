"""Scoped bundle-safe cleanup for migrating an existing source install to a bundled Desktop app.

Never calls ``hermes_cli.uninstall._perform_uninstall`` wholesale:
- preserves all user data under ``HGNULL_HOME`` and Electron ``userData``;
- preserves shell configuration, operating system services and environment settings;
- never touches the running bundled app or bundled ``agent-payload`` symlinks;
- refuses to delete dirty, unpushed, forked, or custom-path checkouts;
- respects active gateway turns unless ``force_stop=True``.
"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Callable

from hermes_cli.bundle_migration._paths import _norm_path_key
from hermes_cli.bundle_migration.inspect import inspect_source_install
from hermes_cli.bundle_migration.launchers import is_valid_source_checkout
from hermes_cli.bundle_migration.models import MigrationResult, SourceServiceRef
from hermes_cli.bundle_migration.pending_state import bundle_migration_lock
from hermes_cli.bundle_migration.service_handoff import (
    _collect_handoff_failures,
    _preflight_service_removability,
    _remove_source_services,
    _reregister_bundled_services,
    _stop_source_gateway_pids,
)


def _remove_path_safe(path: Path) -> bool:
    """Remove a file, symlink, or directory tree (handling Windows read-only git objects)."""
    if not (path.exists() or path.is_symlink()):
        return False
    if path.is_symlink() or path.is_file():
        path.unlink()
        return True
    from hermes_cli.uninstall import _rmtree

    _rmtree(path)
    return True


def _remove_source_shims(shim_paths: tuple[str, ...], *, platform: str, warnings: list[str]) -> list[str]:
    removed: list[str] = []
    for raw in shim_paths:
        shim = Path(raw)
        if not shim.is_symlink():
            continue
        try:
            shim.unlink()
            removed.append(str(shim))
        except OSError as exc:
            warnings.append(f"Could not remove CLI shim {shim}: {exc}")
    return removed


def _prune_stale_update_installs(
    hermes_home: Path,
    keys_to_prune: tuple[str, ...],
    warnings: list[str],
) -> list[str]:
    if not keys_to_prune:
        return []
    from hermes_cli.config import atomic_config_replace
    from hermes_cli.config_backend import CONFIG_FILENAME, local_file_layer

    if (hermes_home / CONFIG_FILENAME).is_symlink():
        return []
    backend, _ = local_file_layer(hermes_home / CONFIG_FILENAME)
    if not backend.exists(hermes_home):
        return []
    cfg_path = hermes_home / CONFIG_FILENAME
    try:
        cfg = backend.read_user_doc(hermes_home)
    except (OSError, ValueError) as exc:
        warnings.append(f"Could not read {cfg_path} to prune update.installs: {exc}")
        return []
    if not isinstance(cfg, dict):
        return []
    update_cfg = cfg.get("update")
    if not isinstance(update_cfg, dict):
        return []
    installs = update_cfg.get("installs")
    if not isinstance(installs, dict):
        return []
    pruned: list[str] = []
    for sha16 in keys_to_prune:
        if sha16 in installs:
            installs.pop(sha16, None)
            pruned.append(f"update.installs.{sha16}")
    if not pruned:
        return []
    if not installs:
        update_cfg.pop("installs", None)
    if not update_cfg:
        cfg.pop("update", None)
    try:
        atomic_config_replace(cfg_path, cfg)
    except (OSError, ValueError) as exc:
        warnings.append(f"Could not save pruned {cfg_path}: {exc}")
        return []
    return pruned


def _remove_source_runtime_trees(
    source_root: Path,
    hermes_home: Path,
    *,
    platform: str,
    warnings: list[str],
) -> list[str]:
    """Only the old checkout's install-specific state belongs to this migration."""
    from pm.filesystem import is_junction

    removed: list[str] = []
    if (hermes_home / "installs").is_symlink() or is_junction(hermes_home / "installs"):
        return removed
    try:
        from pm.environments import install_key

        state_dir = hermes_home / "installs" / install_key(source_root)
        if state_dir.is_dir():
            _remove_path_safe(state_dir)
            removed.append(str(state_dir))
    except (ImportError, OSError, ValueError) as exc:
        warnings.append(f"Could not remove source PM state dir: {exc}")
    return removed


def _remove_gui_leftovers(
    gui_leftovers: tuple[str, ...],
    *,
    running_app_path: Path | None,
    warnings: list[str],
) -> list[str]:
    removed_gui: list[str] = []
    running_key = _norm_path_key(running_app_path) if running_app_path is not None else None
    for raw_gui in gui_leftovers:
        gui_path = Path(raw_gui)
        if running_key is not None and _norm_path_key(gui_path) == running_key:
            continue
        try:
            if _remove_path_safe(gui_path):
                removed_gui.append(str(gui_path))
        except OSError as exc:
            warnings.append(f"Could not remove source GUI artifact {gui_path}: {exc}")
    return removed_gui


def migrate_from_source(
    *,
    source_root: Path | None = None,
    hermes_home: Path | None = None,
    delete_checkout: bool = True,
    require_compatible_switch: bool = False,
    force_stop: bool = False,
    re_register_service: bool = True,
    enable_service_fn: Callable[[str, bool, Path], bool] | None = None,
    running_bundle_root: Path | None = None,
    running_app_path: Path | None = None,
    bundle_version: str | None = None,
    bundle_commit: str | None = None,
    bundle_commit_date: int | None = None,
    platform: str | None = None,
    git_cmd: str | None = None,
    stop_pids_fn: Callable[[tuple[int, ...], Path, list[str]], list[int]] | None = None,
    remove_service_fn: Callable[[SourceServiceRef, str, list[str]], bool] | None = None,
    reregister_service_fn: Callable[[str, bool, Path], bool] | None = None,
) -> MigrationResult:
    """Migrate a source install while retaining profile data.

    Deletion requires exclusive use of the checkout until this call returns.
    The migration lock does not stop editors or external Git jobs. Callers
    unable to stop those writers must pass delete_checkout=False.
    """
    from hermes_constants import get_hermes_home
    from hermes_cli.data_cleanup import _refuse_foreign_location
    from hermes_cli.uninstall import get_project_root

    try:
        lock_home = _refuse_foreign_location(hermes_home or get_hermes_home(), get_project_root())
        candidate = source_root if source_root is not None else lock_home / "hgnull"
        if not is_valid_source_checkout(candidate, hermes_home=lock_home, running_bundle_root=running_bundle_root):
            if source_root is None:
                return MigrationResult(ok=True, status="nothing_to_migrate", source_root=None, deleted_checkout=False)
            return MigrationResult(
                ok=False, status="refused", source_root=str(candidate), deleted_checkout=False,
                error="The selected path is not a managed hgnull checkout in the active profile.",
            )
        if (lock_home / ".bundle-migration.lock").is_symlink():
            raise ValueError("the profile migration lock is linked")
    except (OSError, ValueError, RuntimeError) as exc:
        return MigrationResult(ok=False, status="refused", source_root=None, deleted_checkout=False, error=str(exc))
    try:
        with bundle_migration_lock(lock_home):
            return _migrate_from_source_locked(
                source_root=source_root,
                hermes_home=lock_home,
                delete_checkout=delete_checkout,
                require_compatible_switch=require_compatible_switch,
                force_stop=force_stop,
                re_register_service=re_register_service,
                enable_service_fn=enable_service_fn,
                running_bundle_root=running_bundle_root,
                running_app_path=running_app_path,
                bundle_version=bundle_version,
                bundle_commit=bundle_commit,
                bundle_commit_date=bundle_commit_date,
                platform=platform,
                git_cmd=git_cmd,
                stop_pids_fn=stop_pids_fn,
                remove_service_fn=remove_service_fn,
                reregister_service_fn=reregister_service_fn,
            )
    except TimeoutError:
        return MigrationResult(
            ok=False,
            status="failed",
            source_root=str(source_root) if source_root is not None else None,
            deleted_checkout=False,
            error=f"Another bundle migration is already in progress for {lock_home}.",
        )


def _migrate_from_source_locked(
    *,
    source_root: Path | None,
    hermes_home: Path,
    delete_checkout: bool,
    require_compatible_switch: bool,
    force_stop: bool,
    re_register_service: bool,
    enable_service_fn: Callable[[str, bool, Path], bool] | None,
    running_bundle_root: Path | None,
    running_app_path: Path | None,
    bundle_version: str | None,
    bundle_commit: str | None,
    bundle_commit_date: int | None,
    platform: str | None,
    git_cmd: str | None,
    stop_pids_fn: Callable[[tuple[int, ...], Path, list[str]], list[int]] | None,
    remove_service_fn: Callable[[SourceServiceRef, str, list[str]], bool] | None,
    reregister_service_fn: Callable[[str, bool, Path], bool] | None,
) -> MigrationResult:
    plat = platform or sys.platform
    inspection = inspect_source_install(
        hermes_home,
        explicit_source_root=source_root,
        running_bundle_root=running_bundle_root,
        running_app_path=running_app_path,
        bundle_version=bundle_version,
        bundle_commit=bundle_commit,
        bundle_commit_date=bundle_commit_date,
        platform=plat,
        git_cmd=git_cmd,
    )
    home = Path(inspection.hermes_home)
    warnings: list[str] = list(inspection.warnings)

    if not inspection.found:
        if source_root is not None:
            return MigrationResult(
                ok=False,
                status="refused",
                source_root=str(source_root),
                deleted_checkout=False,
                error=f"Refusing to migrate {source_root}: not a valid git source checkout.",
                warnings=tuple(warnings),
            )
        return MigrationResult(ok=True, status="nothing_to_migrate", source_root=None, deleted_checkout=False)

    assert inspection.source_root is not None
    target_root = Path(inspection.source_root)

    if not is_valid_source_checkout(target_root, hermes_home=home, running_bundle_root=running_bundle_root):
        return MigrationResult(
            ok=False,
            status="refused",
            source_root=str(target_root),
            deleted_checkout=False,
            error=f"Refusing to migrate {target_root}: not a valid git source checkout.",
            warnings=tuple(warnings),
        )

    from hermes_cli.bundle_migration._paths import _profile_homes

    _, profiles_complete = _profile_homes(home)
    if not profiles_complete:
        return MigrationResult(
            ok=False,
            status="refused",
            source_root=str(target_root),
            deleted_checkout=False,
            error=(
                f"Refusing to migrate {target_root}: profile_compatibility_unverified; "
                f"could not enumerate hgnull profiles under {home}."
            ),
            warnings=tuple(warnings),
        )

    if delete_checkout and not inspection.can_delete_checkout:
        reasons = ", ".join(inspection.downgrade_risk.reasons or
                            (inspection.git.keep_reasons if inspection.git else ("unsafe_checkout",)))
        return MigrationResult(
            ok=False,
            status="refused",
            source_root=str(target_root),
            deleted_checkout=False,
            error=f"Refusing to delete {target_root} ({reasons}); retry with --keep-checkout to switch gateway & CLI only.",
            warnings=tuple(warnings),
        )

    if not delete_checkout and require_compatible_switch and inspection.downgrade_risk.reasons:
        reasons = ", ".join(inspection.downgrade_risk.reasons)
        return MigrationResult(
            ok=False,
            status="refused",
            source_root=str(target_root),
            deleted_checkout=False,
            error=(
                f"Refusing to switch {target_root} without explicit --keep-checkout consent "
                f"({reasons}); running gateways were left untouched."
            ),
            warnings=tuple(warnings),
        )

    if inspection.live_work_units and not force_stop:
        return MigrationResult(
            ok=False,
            status="live_work_blocked",
            source_root=str(target_root),
            deleted_checkout=False,
            live_work_units=inspection.live_work_units,
            error="Active gateway work is in progress; confirm force-stop before migrating.",
            warnings=tuple(warnings),
        )

    if remove_service_fn is None:
        unremovable = _preflight_service_removability(inspection.services, platform=plat, warnings=warnings)
        if unremovable:
            return MigrationResult(
                ok=False,
                status="refused",
                source_root=str(target_root),
                deleted_checkout=False,
                warnings=tuple(warnings),
                error=(
                    "Preserved source checkout because source service(s) cannot be modified ("
                    + ", ".join(unremovable)
                    + "); running gateways were left untouched."
                ),
            )

    # 1. Stop & remove source-owned gateway/dashboard services + running source gateway processes.
    removed_services, services_to_reregister = _remove_source_services(
        inspection.services,
        home=home,
        platform=plat,
        re_register_service=re_register_service,
        remove_service_fn=remove_service_fn,
        warnings=warnings,
    )
    stop_failures: list[str] = []
    stopped_pids = (
        stop_pids_fn(inspection.running_gateway_pids, home, warnings)
        if stop_pids_fn is not None
        else _stop_source_gateway_pids(
            inspection.running_gateway_pids,
            home,
            warnings,
            source_root=target_root,
            expected_start_times=dict(inspection.running_gateway_start_times),
            platform=plat,
            stop_failures=stop_failures,
        )
    )

    # 2. Re-register gateway service against the bundled runtime BEFORE removing the source checkout.
    reregistered, clear_failures = _reregister_bundled_services(
        services_to_reregister,
        home=home,
        platform=plat,
        re_register_service=re_register_service,
        reregister_service_fn=reregister_service_fn,
        warnings=warnings,
    )

    handoff_failures = _collect_handoff_failures(
        inspection=inspection,
        removed_services=removed_services,
        stopped_pids=stopped_pids,
        services_to_reregister=services_to_reregister,
        reregistered=reregistered,
        re_register_service=re_register_service,
        clear_failures=clear_failures,
        stop_failures=stop_failures,
    )

    def refuse_after_handoff(error: str) -> MigrationResult:
        return MigrationResult(
            ok=False,
            status="refused",
            source_root=str(target_root),
            deleted_checkout=False,
            stopped_pids=tuple(stopped_pids),
            removed_services=tuple(removed_services),
            reregistered_services=tuple(reregistered),
            warnings=tuple(warnings),
            error=error,
        )

    if handoff_failures:
        return refuse_after_handoff(
            "Preserved source checkout because handoff did not complete: " + "; ".join(handoff_failures)
        )

    from hermes_cli.bundle_migration.git_safety import assess_downgrade_risk, inspect_git_state

    current = inspect_git_state(target_root, hermes_home=home, git_cmd=git_cmd)
    # A gateway may have upgraded the profile while it was shutting down.
    risk = assess_downgrade_risk(
        target_root, home, source_git=current, bundle_version=bundle_version,
        bundle_commit=bundle_commit, bundle_commit_date=bundle_commit_date, git_cmd=git_cmd,
    )
    if delete_checkout and inspection.can_delete_checkout:
        if risk.reasons:
            if risk.warning:
                warnings.append(risk.warning)
            return refuse_after_handoff(f"Source checkout retained. {risk.warning or ', '.join(risk.reasons)}")
        if not current.safe_to_delete or not inspection.git or current.commit != inspection.git.commit:
            return refuse_after_handoff("Source checkout changed during migration. The checkout has been kept.")
    elif risk.reasons and (
        set(risk.reasons) != set(inspection.downgrade_risk.reasons)
        or risk.warning != inspection.downgrade_risk.warning
        or risk.source_schema_version != inspection.downgrade_risk.source_schema_version
        or risk.bundle_schema_version != inspection.downgrade_risk.bundle_schema_version
        or risk.newer_than_bundle != inspection.downgrade_risk.newer_than_bundle
        or risk.schema_newer != inspection.downgrade_risk.schema_newer
        or (
            getattr(inspection.downgrade_risk, "profile_compatibility", None) is not None
            and (
                tuple(getattr(inspection.downgrade_risk, "profile_compatibility", ()))
                != risk.profile_compatibility
                or getattr(inspection.downgrade_risk, "profiles_complete", True) != risk.profiles_complete
            )
        )
    ):
        if risk.warning:
            warnings.append(risk.warning)
        return refuse_after_handoff(
            "Source checkout retained. Compatibility changed during migration. "
            f"{risk.warning or ', '.join(risk.reasons)} "
            "Restart a compatible source gateway from the retained checkout "
            "(for example, run `.venv/bin/hgnull gateway start` there) or retry with a compatible bundle "
            "before continuing."
        )

    # Revalidate ownership immediately before unlinking the previewed artifacts. A checkout kept because
    # another hgnull home may use it keeps its checkout-wide launchers and app copies too.
    from hermes_cli.bundle_migration.launchers import find_source_cli_shims, find_source_gui_leftovers

    shared_checkout_keep = bool(
        inspection.git and "shared_checkout" in inspection.git.keep_reasons
    )
    if shared_checkout_keep:
        warnings.append(
            "Preserved CLI launchers and app copies because the source checkout may be shared with another hgnull home."
        )
        links: tuple[Path, ...] = ()
        apps: tuple[Path, ...] = ()
    else:
        links = tuple(find_source_cli_shims(target_root, home, platform=plat))
        apps = tuple(find_source_gui_leftovers(target_root, home, running_app_path=running_app_path, platform=plat))
    all_shims = tuple(str(path) for path in links if str(path) in inspection.cli_shims)
    removed_shims = _remove_source_shims(all_shims, platform=plat, warnings=warnings)
    # 4. Remove source-built GUI leftovers (never Electron userData or running bundled app).
    removed_gui = _remove_gui_leftovers(
        tuple(str(app) for app in apps if str(app) in inspection.gui_leftovers),
        running_app_path=running_app_path, warnings=warnings
    )

    # 5. Delete checkout + source-only runtimes (only when clean, confirmed, and handoff succeeded).
    deleted_checkout = False
    removed_runtimes: list[str] = []
    if delete_checkout and inspection.can_delete_checkout:
        try:
            deleted_checkout = bool(_remove_path_safe(target_root))
        except OSError as exc:
            warnings.append(f"Could not fully remove source checkout {target_root}: {exc}")
        if not deleted_checkout:
            return MigrationResult(
                ok=False, status="failed", source_root=str(target_root), deleted_checkout=False,
                stopped_pids=tuple(stopped_pids),
                removed_services=tuple(removed_services),
                reregistered_services=tuple(reregistered),
                removed_shims=tuple(removed_shims), removed_gui_leftovers=tuple(removed_gui),
                warnings=tuple(warnings),
                error=(
                    f"Could not remove source checkout {target_root} after gateway handoff; the remaining "
                    "checkout may be partially removed and is not a verified fallback."
                ),
            )
        removed_runtimes = _remove_source_runtime_trees(target_root, home, platform=plat, warnings=warnings)

    pruned_keys = _prune_stale_update_installs(home, inspection.stale_install_keys, warnings)

    # The replacement was installed disabled so a refused handoff can never be started at boot/login.
    # Only now that every handoff check and cleanup step succeeded do we restore automatic startup.
    if reregistered and re_register_service:
        from hermes_cli.bundle_migration.service_handoff import _default_enable_service

        enable = enable_service_fn
        if enable is None:
            # Custom re-registration callbacks own their own lifecycle unless they provide an enable hook.
            enable = _default_enable_service if reregister_service_fn is None else None
        if enable is not None:
            for profile, is_system in services_to_reregister:
                name = f"{profile}{':system' if is_system else ''}"
                if name not in reregistered:
                    continue
                try:
                    enabled = bool(enable(profile, is_system, home))
                except Exception:
                    enabled = False
                if not enabled:
                    warnings.append(
                        f"Could not enable automatic startup for the re-registered gateway service for profile '{profile}'."
                    )

    return MigrationResult(
        ok=True,
        status="migrated" if deleted_checkout else "switched_only",
        source_root=str(target_root),
        deleted_checkout=deleted_checkout,
        stopped_pids=tuple(stopped_pids),
        removed_services=tuple(removed_services),
        reregistered_services=tuple(reregistered),
        removed_shims=tuple(removed_shims),
        removed_gui_leftovers=tuple(removed_gui),
        removed_runtime_trees=tuple(removed_runtimes),
        pruned_config_keys=tuple(pruned_keys),
        warnings=tuple(warnings),
    )
