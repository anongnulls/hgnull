"""hgnull Uninstaller."""

import os
import shutil
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

from hermes_constants import get_hermes_home
from pm.filesystem import is_junction

from hermes_cli._startup_fast import project_root_str
from hermes_cli.colors import Colors, color


def _logger(mark: str, col: str):
    return lambda msg: print(f"{color(mark, col)} {msg}")


log_info = _logger("→", Colors.CYAN)
log_success = _logger("✓", Colors.GREEN)
log_warn = _logger("⚠", Colors.YELLOW)


def _prompt(text: str):
    """``input(text).strip().lower()``; None (after printing "Cancelled.") on Ctrl-C/EOF."""
    try:
        return input(text).strip().lower()
    except (KeyboardInterrupt, EOFError):
        print()
        print("Cancelled.")
        return None


def _cancelled() -> None:
    print()
    print("Uninstall cancelled.")


def _confirm_yes(text: str) -> bool:
    """Ask the user to type ``yes``; False (after the cancel line, unless Ctrl-C/EOF) otherwise."""
    confirm = _prompt(f"Type '{color('yes', Colors.YELLOW)}' {text}: ")
    if confirm != "yes" and confirm is not None:
        _cancelled()
    return confirm == "yes"


def get_project_root() -> Path:
    """Get the project installation directory."""
    return Path(project_root_str())


def code_removal_refusal() -> str | None:
    """Why the uninstaller must not remove this tree's code, or ``None``.

    Sealed trees belong to their installer. For source installs we can
    remove generated artifacts while preserving the checkout.
    """

    from hermes_cli.steward import sealed_steward, steward_uninstall_message

    steward = sealed_steward(get_project_root())
    if steward is None:
        return None
    return steward_uninstall_message(steward)


def _refuse_if_steward_owned() -> None:
    """Exit with the steward's instructions when code removal is forbidden."""
    refusal = code_removal_refusal()
    if refusal is None:
        return
    print()
    print(refusal)
    print()
    raise SystemExit(1)


def managed_cli_links(project_root: Path) -> list[Path]:
    """Only links created by the source installer in the explicitly selected directory."""
    selected = os.environ.get("HGNULL_BIN_DIR")
    if not selected:
        return []
    directory = project_root / selected
    if directory.is_symlink() or is_junction(directory):
        return []
    links = []
    for name in ("hgnull", "hgnull-acp"):
        link = directory.resolve() / name
        target = project_root / ".venv" / "bin" / name
        if link.is_symlink() and link.readlink() == target:
            links.append(link)
    return links


def remove_legacy_runtime_trees(hermes_home: Path) -> list[Path]:
    """Clean up the old profile-local runtime layout without traversing links."""

    removed: list[Path] = []

    node_tree = hermes_home / "node"
    if not node_tree.is_symlink() and not is_junction(node_tree) and node_tree.is_dir():
        try:
            shutil.rmtree(node_tree, ignore_errors=False)
            removed.append(node_tree)
        except Exception as e:
            log_warn(f"Could not remove {node_tree}: {e}")

    bin_dir = hermes_home / "bin"
    if bin_dir.is_symlink() or is_junction(bin_dir):
        return removed
    for uv_name in ("uv", "uv.exe"):
        uv_binary = hermes_home / "bin" / uv_name
        if not uv_binary.is_symlink() and uv_binary.is_file():
            try:
                uv_binary.unlink()
                removed.append(uv_binary)
            except Exception as e:
                log_warn(f"Could not remove {uv_binary}: {e}")

    return removed


def _is_windows() -> bool:
    return sys.platform == "win32"


def _is_default_hermes_home(hermes_home: Path) -> bool:
    """Return True when ``hermes_home`` points at the default (non-profile) root."""
    try:
        from hermes_constants import get_default_hermes_root
        return hermes_home.resolve() == get_default_hermes_root().resolve()
    except Exception:
        return False


def _discover_named_profiles():
    """Enumerate local profiles without probing shell aliases or service managers."""
    from hermes_constants import PROFILE_ID_RE, named_profile_has_identity

    root = get_hermes_home() / "profiles"
    if root.is_symlink() or is_junction(root) or not root.is_dir():
        return []
    return [
        SimpleNamespace(name=p.name, path=p)
        for p in sorted(root.iterdir())
        if PROFILE_ID_RE.fullmatch(p.name) and not p.is_symlink() and not is_junction(p)
        and p.is_dir() and named_profile_has_identity(p)
    ]


def run_data_uninstall(args):
    """Erase this home's data, preserving installed runtimes and sibling profiles."""
    from hermes_cli.data_cleanup import guard_data_removal_home, plan_data_removal, remove_data

    home = get_hermes_home()
    try:
        userdata = getattr(args, "desktop_userdata", None)
        home = guard_data_removal_home(home, get_project_root())
        plan = plan_data_removal(home, get_project_root(), Path(userdata) if userdata else None)
    except (OSError, ValueError, RuntimeError) as exc:
        log_warn(str(exc))
        raise SystemExit(1) from exc
    if not plan.remove:
        print(f"No hgnull user data found in {home}.")
        return
    print("Data-only removal: installed code and other profiles stay intact.")
    print("Will remove:")
    for path in plan.remove:
        print(f"  {path}")
    if plan.keep:
        print("Kept intact:")
        for path in plan.keep:
            print(f"  {path}")
    if bool(getattr(args, "dry_run", False)):
        print("Dry run: no data or processes changed.")
        return
    if not bool(getattr(args, "yes", False)) and not _confirm_yes("to remove this home's data"):
        return
    from hermes_cli.data_cleanup_holders import quiescent_home

    try:
        guard_data_removal_home(plan.home, get_project_root())
        with quiescent_home(plan.home):
            removed, failed = remove_data(plan)
    except (OSError, ValueError, RuntimeError) as exc:
        log_warn(f"No data removed: {exc}")
        raise SystemExit(1) from exc
    for path in removed:
        log_success(f"Removed {path}")
    if failed:
        print("hgnull data was only partially removed. Surviving targets:")
        for path, reason in failed:
            log_warn(f"{path}: {reason}")
        raise SystemExit(1)
    log_success("hgnull data removed.")


def run_gui_uninstall(args):
    """Remove native app artifacts, preserving chat data and the shared dashboard."""
    from hermes_cli.gui_uninstall import gui_install_summary, gui_targets, uninstall_gui

    _refuse_if_steward_owned()
    try:
        home = get_hermes_home()
        summary = gui_install_summary(home)
        if not summary["gui_installed"]:
            print("No managed desktop app or window state found.")
            return
        print("Desktop app removal")
        for path in gui_targets(summary, remove_userdata=True):
            print(f"  {path}")
        print("The checkout, dashboard, CLI and chat data will be kept.")
        if getattr(args, "dry_run", False):
            print("Dry run: no files or processes changed.")
            return
        if not getattr(args, "yes", False) and not _confirm_yes("to remove the desktop app"):
            return
        uninstall_gui(home)
    except (OSError, ValueError, RuntimeError) as exc:
        log_warn(f"Desktop uninstall did not finish: {exc}")
        raise SystemExit(1) from exc


def dispatch_uninstall(args, *, require_tty) -> None:
    """Route ``hgnull uninstall`` flags, including bundle-safe ``--migrate-from-source``."""
    import json

    if getattr(args, "gui_summary", False):
        from hermes_cli.gui_uninstall import gui_install_summary

        try:
            print(json.dumps(gui_install_summary()))
        except (OSError, ValueError, RuntimeError) as exc:
            print(json.dumps({"error": str(exc)}))
            raise SystemExit(1) from exc
        return

    migrate_arg = getattr(args, "migrate_from_source", None)
    inspect_migration = bool(getattr(args, "inspect_source_migration", False))
    if migrate_arg is not None and not str(migrate_arg).strip():
        import sys as _sys

        print("Error: --migrate-from-source requires a non-empty checkout path.", file=_sys.stderr)
        raise SystemExit(2)

    if inspect_migration or migrate_arg is not None:
        if (
            migrate_arg is not None
            and not getattr(args, "yes", False)
            and not getattr(args, "dry_run", False)
        ):
            require_tty("uninstall --migrate-from-source")
        from hermes_cli.bundle_migration import cleanup_source_install_cli

        code = cleanup_source_install_cli(args)
        if code:
            raise SystemExit(code)
        return

    migration_only_flags = [
        flag
        for attr, flag, is_bool in (
            ("keep_checkout", "--keep-checkout", True),
            ("force_stop", "--force-stop", True),
            ("no_reregister_service", "--no-reregister-service", True),
            ("running_app_path", "--running-app-path", False),
            ("bundle_version", "--bundle-version", False),
            ("bundle_commit", "--bundle-commit", False),
            ("bundle_commit_date", "--bundle-commit-date", False),
            ("json", "--json", True),
        )
        if (bool(getattr(args, attr, False)) if is_bool else getattr(args, attr, None) is not None)
    ]
    if migration_only_flags:
        import sys as _sys

        print(
            f"Error: {', '.join(migration_only_flags)} can only be used with --migrate-from-source <PATH>.",
            file=_sys.stderr,
        )
        raise SystemExit(2)

    if getattr(args, "data", False):
        if not getattr(args, "yes", False) and not getattr(args, "dry_run", False):
            require_tty("uninstall --data")
        run_data_uninstall(args)
        return

    if getattr(args, "gui", False):
        if not getattr(args, "yes", False) and not getattr(args, "dry_run", False):
            require_tty("uninstall --gui")
        run_gui_uninstall(args)
        return

    if not getattr(args, "yes", False) and not getattr(args, "dry_run", False):
        require_tty("uninstall")
    run_uninstall(args)


def run_uninstall(args):
    """Remove generated installation artifacts and optionally the selected profile."""

    _refuse_if_steward_owned()

    from hermes_cli.data_cleanup import guard_data_removal_home, guard_whole_home_removal

    project_root = get_project_root()
    configured_home = get_hermes_home()
    full_flag = bool(getattr(args, "full", False))
    # Apply the same location and ownership checks to preview and execution.
    hermes_home = _guarded_home(
        guard_whole_home_removal if full_flag else guard_data_removal_home, configured_home, project_root)
    if bool(getattr(args, "dry_run", False)):
        _print_uninstall_dry_run(
            project_root=project_root, hermes_home=hermes_home, full_uninstall=full_flag)
        return

    if getattr(args, "yes", False):
        # Unattended cleanup never inspects or removes another profile.
        _perform_uninstall(
            project_root=project_root, hermes_home=hermes_home, full_uninstall=full_flag,
            remove_profiles=False, named_profiles=[])
        return

    named_profiles = _discover_named_profiles() if _is_default_hermes_home(hermes_home) else []
    print("Uninstall")
    _print_targets(project_root, hermes_home)
    print(f"  Active profile: {hermes_home}")
    if named_profiles:
        print("Other profiles detected:")
        for p in named_profiles:
            print(f"  {p.name}: {p.path}")
    print()
    print("  1) Remove installed links and the desktop app, keep configuration and data")
    print("  2) Also permanently remove the active profile, including sessions, keys and logs")
    print("  3) Cancel")

    choice = _prompt(color("Select option [1/2/3]: ", Colors.BOLD))
    if choice is None:
        return

    if choice not in {"1", "2"}:
        _cancelled()
        return

    full_uninstall = (choice == "2")
    if full_uninstall:
        _guarded_home(guard_whole_home_removal, configured_home, project_root)

    remove_profiles = False
    n_profiles = len(named_profiles)
    profile_names = ", ".join(p.name for p in named_profiles)
    if full_uninstall and named_profiles:
        print()
        print(color("Other profiles will NOT be removed by default.", Colors.YELLOW))
        print(f"Found {n_profiles} named profile(s): {profile_names}")
        print()
        resp = _prompt(color(f"Also remove these {n_profiles} profile(s)? [y/N]: ", Colors.BOLD))
        if resp is None:
            return
        remove_profiles = resp in {"y", "yes"}

    # Final confirmation
    print()
    if full_uninstall:
        print(color("This will permanently delete the selected profile data.", Colors.RED, Colors.BOLD))
        print(color("   Including: configs, API keys, sessions, scheduled jobs, logs", Colors.RED))
        if remove_profiles:
            print(color(f"   Plus {n_profiles} profile(s): {profile_names}", Colors.RED))
    else:
        print("Your checkout, configuration and data will be kept.")

    print()
    if not _confirm_yes("to confirm"):
        return

    _perform_uninstall(
        project_root=project_root, hermes_home=hermes_home, full_uninstall=full_uninstall,
        remove_profiles=remove_profiles, named_profiles=named_profiles)


def _guarded_home(guard, home: Path, project_root: Path) -> Path:
    """``guard(home, project_root)``, or exit before anything is removed when it refuses."""
    try:
        return guard(home, project_root)
    except (OSError, ValueError, RuntimeError) as exc:
        log_warn(str(exc))
        log_info(f"Nothing was removed. HGNULL_HOME is {home}: check where it is set "
                 "(shell profile, service environment, or a hgnull .env file).")
        raise SystemExit(1) from exc


def _print_targets(project_root: Path, hermes_home: Path) -> None:
    from hermes_cli.gui_uninstall import gui_install_summary, gui_targets

    print(f"  Keep source checkout and virtual environment: {project_root}")
    for path in managed_cli_links(project_root) + gui_targets(gui_install_summary(hermes_home), remove_userdata=False):
        print(f"  Remove: {path}")
    print("  External links and copies require HGNULL_BIN_DIR and HGNULL_APP_INSTALL_DIR respectively.")


def _print_uninstall_dry_run(*, project_root: Path, hermes_home: Path, full_uninstall: bool) -> None:
    """Preview without contacting any running processes."""
    print("Dry run: no files or processes will be changed.")
    _print_targets(project_root, hermes_home)
    if not full_uninstall:
        print(f"  Keep profile: {hermes_home}")
    else:
        print(f"  Remove profile: {hermes_home}")
        profiles = _discover_named_profiles() if _is_default_hermes_home(hermes_home) else []
        if profiles:
            print("  Named profiles (kept unless separately confirmed):")
            for prof in profiles:
                print(f"    - {prof.name}: {prof.path}")


def _rmtree(path: Path) -> None:
    """``shutil.rmtree`` that also clears Windows read-only bits.

    Git stores objects read-only, and the Windows installer puts the checkout
    inside HGNULL_HOME, so a plain rmtree of the home fails there with WinError 5.
    """
    if _is_windows():
        from hermes_cli.fs_utils import rmtree_force
        rmtree_force(path)
    else:
        shutil.rmtree(path)


def _rmtree_step(path: Path, *, indent: str = "", fully: bool = True) -> bool:
    """Best-effort ``rmtree`` with the shared success/warning lines.

    Return whether ``path`` is gone afterwards, so callers that promise a
    complete removal can refuse to report success.
    """
    try:
        if path.exists():
            _rmtree(path)
            log_success(f"{indent}Removed {path}")
    except Exception as e:
        log_warn(f"{indent}Could not {'fully ' if fully else ''}remove {path}: {e}")
        if fully:
            log_info("You may need to manually remove it")
    return not (path.exists() or path.is_symlink())


def _remove_default_data_preserving_profiles(hermes_home: Path) -> bool:
    """Remove default-profile data while retaining ``profiles/``.

    Return whether every targeted entry was removed so a partial full uninstall
    cannot be reported as complete.  Named profiles stay in place even when a
    sibling removal fails.
    """
    profiles_root = hermes_home / "profiles"
    if not (profiles_root.is_symlink() or profiles_root.exists()):
        return _rmtree_step(hermes_home)

    try:
        children = list(hermes_home.iterdir())
    except OSError as e:
        log_warn(f"Could not inspect {hermes_home}: {e}")
        log_info("You may need to manually remove its default-profile data")
        return False

    failed = False
    for child in children:
        if child == profiles_root:
            continue
        try:
            # lstat, as remove_data does: a stale gateway socket or FIFO is neither a file nor a directory.
            mode = child.lstat().st_mode
            if is_junction(child):
                child.rmdir()  # the link itself, never its target
            elif child.is_symlink() or not stat.S_ISDIR(mode):
                if _is_windows() and stat.S_ISREG(mode):
                    os.chmod(child, stat.S_IWRITE)
                child.unlink()
            else:
                _rmtree(child)
        except OSError as e:
            failed = True
            log_warn(f"Could not remove {child}: {e}")
    if failed:
        log_warn(f"Default-profile data was only partially removed from {hermes_home}")
    else:
        log_success(f"Removed default-profile data from {hermes_home}")
    log_info(f"Preserved named profiles in {profiles_root}")
    return not failed


def _remove_home(hermes_home: Path) -> None:
    """The full wipe's last step; named profiles stay unless the user opted in."""
    log_info("Removing configuration and data...")
    removed_home = _remove_default_data_preserving_profiles(hermes_home)
    if not removed_home:
        log_warn(f"Uninstall did not finish: hgnull data is still present in {hermes_home}")
        raise SystemExit(1)


def _perform_uninstall(
    *,
    project_root: Path,
    hermes_home: Path,
    full_uninstall: bool,
    remove_profiles: bool,
    named_profiles: list,
) -> None:
    """Keep user-owned source and shell state. Recheck destructive targets after confirmation."""
    from contextlib import ExitStack
    from hermes_cli.data_cleanup import guard_data_removal_home, guard_whole_home_removal
    from hermes_cli.gui_uninstall import uninstall_gui

    try:
        guard = guard_whole_home_removal if full_uninstall else guard_data_removal_home
        home = guard(hermes_home, project_root)
        if home != hermes_home:
            raise ValueError("the profile location changed during confirmation")
        to_wipe = [home]
        with ExitStack() as stack:
            if full_uninstall and home.is_dir():
                from hermes_cli.data_cleanup_holders import quiescent_home

                if remove_profiles:
                    for profile in named_profiles:
                        path = guard_whole_home_removal(profile.path, project_root)
                        if path.parent != home / "profiles":
                            raise ValueError("named profile location changed during confirmation")
                        to_wipe.append(path)
                for target in to_wipe:
                    stack.enter_context(quiescent_home(target))
                if _is_windows():
                    # Windows forbids unlinking open lock files.
                    stack.close()
            uninstall_gui(home, remove_userdata=False)
            for link in managed_cli_links(project_root):
                link.unlink()
                log_success(f"Removed {link}")
            if full_uninstall:
                if remove_profiles:
                    for target in to_wipe[1:]:
                        if not _rmtree_step(target):
                            raise OSError(f"could not remove {target}")
                    # Only remove the container if all its entries were explicitly selected.
                    profiles = home / "profiles"
                    if not profiles.is_symlink() and not is_junction(profiles) and profiles.is_dir() and not any(profiles.iterdir()):
                        profiles.rmdir()
                _remove_home(home)
            else:
                log_info(f"Keeping configuration and data in {home}")
    except (OSError, ValueError, RuntimeError) as exc:
        log_warn(f"Uninstall did not finish: {exc}")
        raise SystemExit(1) from exc
    log_success("Uninstall Complete")
    print(f"Kept source checkout and virtual environment at {project_root}.")


class _UninstallArgs:
    """Lightweight args namespace for the module entrypoint below."""

    def __init__(self, *, mode: str, desktop_userdata: Path | None = None):
        self.gui = mode == "gui"
        self.gui_summary = False
        self.full = mode == "full"
        self.data = mode == "data"
        self.yes = True  # the module entrypoint is always non-interactive
        self.desktop_userdata = desktop_userdata


def main(argv=None) -> int:
    """Non-interactive entry point for confirmed desktop removal requests."""

    import argparse
    parser = argparse.ArgumentParser(prog="python -m hermes_cli.uninstall")
    parser.add_argument(
        "--mode",
        choices=["gui", "lite", "full", "data"],
        required=True,
        help="gui = desktop only, lite = app and links, full = also remove profile, data = profile data only",
    )
    parser.add_argument("--desktop-userdata", type=Path, help=argparse.SUPPRESS)
    ns = parser.parse_args(argv)
    if ns.desktop_userdata is not None and ns.mode != "data":
        parser.error("--desktop-userdata requires --mode data")
    args = _UninstallArgs(mode=ns.mode, desktop_userdata=ns.desktop_userdata)

    if args.data:
        run_data_uninstall(args)
    elif args.gui:
        run_gui_uninstall(args)
    else:
        run_uninstall(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
