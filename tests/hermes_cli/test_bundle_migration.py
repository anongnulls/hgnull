"""Behavior tests for bundled desktop source-to-bundle migration (HACORE-860): core flow, git safety, and CLI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest

from hermes_cli.bundle_migration import (
    assess_downgrade_risk,
    compare_versions,
    inspect_git_state,
    inspect_source_install,
    is_official_origin_url,
    migrate_from_source,
)
from tests.hermes_cli.bundle_migration_test_support import (
    _fake_bundle_root,
    _git,
    _init_source_repo,
    _seed_hermes_home,
)


@pytest.fixture(autouse=True)
def _isolate_machine_homes(tmp_path, monkeypatch):
    from hermes_cli import install_state

    places = install_state.Places(
        markers=(tmp_path / "machine-marker",),
        sources=(install_state._active_root,),
    )
    monkeypatch.setattr(install_state, "machine_places", lambda: places)


def test_official_origin_url_matching() -> None:
    assert is_official_origin_url("https://github.com/heuraxiom/hgnull")
    assert is_official_origin_url("https://github.com/heuraxiom/hgnull.git")
    assert is_official_origin_url("git@github.com:heuraxiom/hgnull.git")
    assert is_official_origin_url("ssh://git@github.com/Heuraxiom/Hgnull.git")
    assert not is_official_origin_url("https://github.com/someone-else/hgnull.git")
    assert not is_official_origin_url("git@gitlab.com:heuraxiom/hgnull.git")
    assert not is_official_origin_url("")
    assert not is_official_origin_url(None)



def test_repointed_origin_does_not_make_cached_commits_recoverable(tmp_path):
    source = tmp_path / "hgnull"
    tip = _init_source_repo(source, origin_url="https://github.com/example/hgnull.git")
    record = source / ".git" / "FETCH_HEAD"
    record.write_text(f"{tip}\t\tbranch 'main' of https://github.com/example/hgnull\n")
    _git(source, "remote", "set-url", "origin", "https://github.com/heuraxiom/hgnull.git")
    def inspect():
        return inspect_git_state(source, hermes_home=tmp_path, git_cmd="git")

    assert not inspect().safe_to_delete
    record.write_text(f"{tip}\t\tbranch 'main' of https://github.com/heuraxiom/hgnull\n")
    assert inspect().safe_to_delete
    _git(source, "checkout", "-b", "feature")
    _git(source, "commit", "--allow-empty", "-m", "local work")
    _git(source, "update-ref", "refs/remotes/origin/feature", "HEAD")
    _git(source, "checkout", "main")
    # Only the stale tracking branch covers feature. Both main refs match FETCH_HEAD.
    state = inspect()
    assert not state.safe_to_delete
    assert "unverified_remote_refs" in state.keep_reasons
    _git(source, "update-ref", "refs/remotes/origin/main", "refs/heads/feature")
    assert not inspect().safe_to_delete


def test_confirmation_cannot_upgrade_keep_to_delete(tmp_path, monkeypatch, capsys):
    from hermes_cli.bundle_migration import cli

    source = tmp_path / "hgnull"
    tip = _init_source_repo(source)
    preview = SimpleNamespace(found=True, source_root=str(source), hermes_home=str(tmp_path),
                              services=(), downgrade_risk=SimpleNamespace(warning=None),
                              can_delete_checkout=False)
    monkeypatch.setattr(cli, "inspect_source_install", lambda **kw: preview)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    def confirm(prompt):
        assert "will keep" in capsys.readouterr().out
        (source / ".git" / "FETCH_HEAD").write_text(
            f"{tip}\t\tbranch 'main' of https://github.com/heuraxiom/hgnull\n")
        return "yes"

    def migrate(**kwargs):
        assert inspect_git_state(source, hermes_home=tmp_path, git_cmd="git").safe_to_delete
        assert kwargs["delete_checkout"] is False
        assert kwargs["require_compatible_switch"] is True
        return SimpleNamespace(ok=True, status="switched_only")

    monkeypatch.setattr("builtins.input", confirm)
    monkeypatch.setattr(cli, "migrate_from_source", migrate)
    assert cli.cleanup_source_install_cli(SimpleNamespace(source_root=str(source))) == 0


def test_cli_compatibility_refusal_requires_explicit_keep_checkout(tmp_path, monkeypatch, capsys):
    from hermes_cli.bundle_migration import cli

    source = tmp_path / "hgnull"
    _init_source_repo(source)
    warning = "Your existing hgnull data uses database schema v11, which is newer than this bundled release."
    preview = SimpleNamespace(
        found=True,
        source_root=str(source),
        hermes_home=str(tmp_path),
        services=(),
        downgrade_risk=SimpleNamespace(warning=warning, reasons=("state_db_schema_newer",)),
        warnings=(warning,),
        can_delete_checkout=False,
        cli_shims=(),
        dangling_shims=(),
        gui_leftovers=(),
        stale_install_keys=(),
    )
    monkeypatch.setattr(cli, "inspect_source_install", lambda **kw: preview)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    def unexpected_input(_prompt=""):
        raise AssertionError("compatibility refusal must happen before interactive confirmation")

    monkeypatch.setattr("builtins.input", unexpected_input)
    calls = []
    monkeypatch.setattr(cli, "migrate_from_source", lambda **kwargs: calls.append(kwargs))
    args = SimpleNamespace(
        source_root=str(source),
        migrate_from_source=None,
        keep_checkout=False,
        force_stop=False,
        no_reregister_service=False,
        yes=False,
        dry_run=False,
        json=False,
        running_app_path=None,
        bundle_version=None,
        bundle_commit=None,
        bundle_commit_date=None,
        command=None,
        inspect_source_migration=False,
    )
    assert cli.cleanup_source_install_cli(args) == 1
    out = capsys.readouterr()
    assert calls == []
    assert "Refusing to switch" in out.err
    assert "--keep-checkout" in out.err
    assert "state_db_schema_newer" in out.err

    # Explicit --keep-checkout is the separate consent to switch the gateway without deleting files.
    args.keep_checkout = True
    seen = []

    def confirm(_prompt=""):
        rendered = capsys.readouterr().out
        assert "will keep" in rendered
        assert "WARNING: " + warning in rendered
        return "yes"

    def migrate(**kwargs):
        seen.append(kwargs)
        return SimpleNamespace(
            ok=True,
            status="switched_only",
            stopped_pids=(123,),
            removed_services=(),
            reregistered_services=(),
            warnings=(),
            deleted_checkout=False,
        )

    monkeypatch.setattr("builtins.input", confirm)
    monkeypatch.setattr(cli, "migrate_from_source", migrate)
    assert cli.cleanup_source_install_cli(args) == 0
    assert len(seen) == 1
    assert seen[0]["delete_checkout"] is False
    assert seen[0]["require_compatible_switch"] is False
    out = capsys.readouterr()
    assert "Stopped source gateway process(es): 123." in out.out
    assert "no replacement gateway service was registered" in out.out
    assert "hgnull gateway start" in out.out


def test_cli_absent_source_root_with_compatibility_warning_does_not_crash(tmp_path, monkeypatch, capsys):
    from hermes_cli.bundle_migration import cli

    invalid = tmp_path / "missing"
    preview = SimpleNamespace(
        found=False,
        source_root=None,
        hermes_home=str(tmp_path),
        services=(),
        downgrade_risk=SimpleNamespace(warning="newer", reasons=("state_db_schema_newer",)),
        warnings=("newer",),
        can_delete_checkout=False,
        cli_shims=(),
        dangling_shims=(),
        gui_leftovers=(),
        stale_install_keys=(),
    )
    monkeypatch.setattr(cli, "inspect_source_install", lambda **kw: preview)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "yes")
    calls = []

    def migrate(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(ok=False, status="refused", error="Refusing invalid checkout", warnings=())

    monkeypatch.setattr(cli, "migrate_from_source", migrate)
    args = SimpleNamespace(
        source_root=str(invalid),
        migrate_from_source=None,
        keep_checkout=False,
        force_stop=False,
        no_reregister_service=False,
        yes=False,
        dry_run=False,
        json=False,
        running_app_path=None,
        bundle_version=None,
        bundle_commit=None,
        bundle_commit_date=None,
        command=None,
        inspect_source_migration=False,
    )
    assert cli.cleanup_source_install_cli(args) == 1
    out = capsys.readouterr()
    assert calls
    assert calls[0]["delete_checkout"] is False
    assert calls[0]["require_compatible_switch"] is True
    assert "Refusing invalid checkout" in out.err


def test_cli_reports_partial_checkout_removal_after_handoff(tmp_path, monkeypatch, capsys):
    from hermes_cli.bundle_migration import cli
    from hermes_cli.bundle_migration.models import MigrationResult

    source = tmp_path / "home" / "hgnull"
    source.mkdir(parents=True)
    result = MigrationResult(
        ok=False,
        status="failed",
        source_root=str(source),
        deleted_checkout=False,
        stopped_pids=(123,),
        removed_services=("systemd_user:hermes-gateway",),
        reregistered_services=("default",),
        warnings=("Could not fully remove source checkout: boom",),
        error=(
            "Could not remove source checkout after gateway handoff; the remaining checkout may be "
            "partially removed and is not a verified fallback."
        ),
    )
    monkeypatch.setattr(cli, "migrate_from_source", lambda **kwargs: result)
    args = SimpleNamespace(
        source_root=str(source),
        migrate_from_source=None,
        keep_checkout=False,
        force_stop=False,
        no_reregister_service=False,
        yes=True,
        dry_run=False,
        json=False,
        running_app_path=None,
        bundle_version=None,
        bundle_commit=None,
        bundle_commit_date=None,
        command=None,
        inspect_source_migration=False,
    )
    assert cli.cleanup_source_install_cli(args) == 1
    err = capsys.readouterr().err
    assert "not a verified fallback" in err
    assert "re-registered service(s) target the bundled runtime" in err
    assert "Restart a compatible gateway" not in err


def test_cli_reports_gateway_handoff_on_success(tmp_path, monkeypatch, capsys):
    from hermes_cli.bundle_migration import cli
    from hermes_cli.bundle_migration.models import MigrationResult

    source = tmp_path / "hgnull"
    source.mkdir()
    result = MigrationResult(
        ok=True,
        status="migrated",
        source_root=str(source),
        deleted_checkout=True,
        stopped_pids=(123,),
        removed_services=("systemd_user:hermes-gateway",),
        reregistered_services=("default",),
        warnings=("gateway stopped",),
    )
    monkeypatch.setattr(cli, "migrate_from_source", lambda **kwargs: result)
    args = SimpleNamespace(
        source_root=str(source),
        migrate_from_source=None,
        keep_checkout=False,
        force_stop=False,
        no_reregister_service=False,
        yes=True,
        dry_run=False,
        json=False,
        running_app_path=None,
        bundle_version=None,
        bundle_commit=None,
        bundle_commit_date=None,
        command=None,
        inspect_source_migration=False,
    )
    assert cli.cleanup_source_install_cli(args) == 0
    captured = capsys.readouterr()
    assert "Source migration complete (migrated)." in captured.out
    assert "Stopped source gateway process(es): 123." in captured.out
    assert "Removed source service(s): systemd_user:hermes-gateway." in captured.out
    assert "Re-registered service(s): default." in captured.out
    assert "hgnull gateway start" in captured.out
    assert "gateway stopped" in captured.err


@pytest.mark.parametrize("case", ["newer", "same-schema", "during-stop", "unreadable"])
def test_newer_profile_keeps_clean_canonical_checkout(tmp_path, monkeypatch, case):
    from hermes_cli.bundle_migration import git_safety

    home = tmp_path / "home"
    source = home / "hgnull"
    _init_source_repo(source)
    (source / "gnull-contract.json").write_text(json.dumps({"name": "hgnull", "envPrefix": "HGNULL"}))
    _git(source, "add", "gnull-contract.json")
    _git(source, "commit", "-m", "managed checkout")
    tip = _git(source, "rev-parse", "HEAD")
    _git(source, "update-ref", "refs/remotes/origin/main", tip)
    (source / ".git" / "FETCH_HEAD").write_text(
        f"{tip}\t\tbranch 'main' of https://github.com/heuraxiom/hgnull\n")
    monkeypatch.setattr(git_safety, "_bundle_schema_version", lambda: 10)
    assert inspect_source_install(home).can_delete_checkout

    def seed_profile():
        from contextlib import closing

        with closing(sqlite3.connect(home / "state.db")) as db, db:
            db.execute("CREATE TABLE schema_version (version INTEGER)")
            db.execute("INSERT INTO schema_version VALUES (?)", (10 if case == "same-schema" else 11,))
            db.execute("CREATE TABLE session_admissions (session_id TEXT)")
            db.execute("INSERT INTO session_admissions VALUES ('example')")

    if case == "during-stop":
        def stop(pids, home, warnings):
            seed_profile()
            warnings.append("gateway stopped")
            return [123]

        result = migrate_from_source(hermes_home=home, delete_checkout=True, bundle_commit=tip, stop_pids_fn=stop)
        assert result.status == "refused" and "schema v11" in result.error
        assert result.stopped_pids == (123,)
        assert "gateway stopped" in result.warnings
    else:
        if case == "unreadable":
            (home / "state.db").write_bytes(b"unreadable")
            assert not inspect_source_install(home, bundle_commit=tip).can_delete_checkout
        else:
            seed_profile()
        if case == "same-schema":
            assert inspect_source_install(home, bundle_commit=tip).can_delete_checkout
        inspection = inspect_source_install(home)
        assert inspection.git.safe_to_delete and not inspection.can_delete_checkout
        reason = "state_db_schema_newer" if case == "newer" else "profile_compatibility_unverified"
        result = migrate_from_source(hermes_home=home, delete_checkout=True)
        assert result.status == "refused" and reason in result.error
    assert (source / ".git").is_dir()


def test_switch_only_refuses_if_compatibility_changes_during_stop(tmp_path, monkeypatch):
    from contextlib import closing
    from hermes_cli.bundle_migration import git_safety

    home = tmp_path / "home"
    source, tip = _clean_managed_checkout(home)
    monkeypatch.setattr(git_safety, "_bundle_schema_version", lambda: 10)

    def seed_upgraded_profile():
        with closing(sqlite3.connect(home / "state.db")) as db, db:
            db.execute("CREATE TABLE schema_version (version INTEGER)")
            db.execute("INSERT INTO schema_version VALUES (11)")

    def stop(pids, home_arg, warnings):
        seed_upgraded_profile()
        warnings.append("gateway stopped")
        return [123]

    result = migrate_from_source(
        hermes_home=home,
        delete_checkout=False,
        bundle_commit=tip,
        platform="linux",
        stop_pids_fn=stop,
    )
    assert result.status == "refused"
    assert result.stopped_pids == (123,)
    assert "schema v11" in (result.error or "")
    assert "Restart a compatible source gateway from the retained checkout" in (result.error or "")
    assert "gateway stopped" in result.warnings
    assert (source / ".git").is_dir()


def test_switch_only_refuses_when_second_profile_becomes_incompatible_during_stop(tmp_path, monkeypatch):
    from contextlib import closing
    from hermes_cli.bundle_migration import git_safety

    home = tmp_path / "home"
    source, tip = _clean_managed_checkout(home)
    monkeypatch.setattr(git_safety, "_bundle_schema_version", lambda: 10)

    def seed_schema(path: Path, version: int):
        path.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path / "state.db")) as db, db:
            db.execute("CREATE TABLE schema_version (version INTEGER)")
            db.execute("INSERT INTO schema_version VALUES (?)", (version,))

    seed_schema(home / "profiles" / "work", 12)
    seed_schema(home / "profiles" / "ops", 11)
    inspection = inspect_source_install(home, bundle_commit=tip)
    assert "state_db_schema_newer" in inspection.downgrade_risk.reasons
    assert inspection.downgrade_risk.source_schema_version == 12

    def stop(pids, home_arg, warnings):
        with closing(sqlite3.connect(home_arg / "profiles" / "ops" / "state.db")) as db, db:
            db.execute("UPDATE schema_version SET version = 12")
        warnings.append("gateway stopped")
        return [123]

    result = migrate_from_source(
        hermes_home=home,
        delete_checkout=False,
        bundle_commit=tip,
        platform="linux",
        stop_pids_fn=stop,
    )
    assert result.status == "refused"
    assert result.stopped_pids == (123,)
    assert "Compatibility changed during migration" in (result.error or "")
    assert "Restart a compatible source gateway from the retained checkout" in (result.error or "")
    assert source.exists()


def test_inferred_keep_refuses_incompatible_switch_before_shutdown(tmp_path, monkeypatch):
    from contextlib import closing
    from hermes_cli.bundle_migration import git_safety

    home = tmp_path / "home"
    source, tip = _clean_managed_checkout(home)
    monkeypatch.setattr(git_safety, "_bundle_schema_version", lambda: 10)
    with closing(sqlite3.connect(home / "state.db")) as db, db:
        db.execute("CREATE TABLE schema_version (version INTEGER)")
        db.execute("INSERT INTO schema_version VALUES (11)")
    stopped = []

    def stop(pids, home_arg, warnings):
        stopped.append(True)
        return [123]

    result = migrate_from_source(
        hermes_home=home,
        delete_checkout=False,
        require_compatible_switch=True,
        bundle_commit=tip,
        platform="linux",
        stop_pids_fn=stop,
    )
    assert result.ok is False
    assert result.status == "refused"
    assert "explicit --keep-checkout" in (result.error or "")
    assert "state_db_schema_newer" in (result.error or "")
    assert stopped == []
    assert (source / ".git").is_dir()


def test_failed_checkout_removal_preserves_handoff_record(tmp_path, monkeypatch):
    from hermes_cli.bundle_migration import cleanup

    home = tmp_path / "home"
    source, tip = _clean_managed_checkout(home)
    assert inspect_source_install(home, bundle_commit=tip).can_delete_checkout
    original_remove = cleanup._remove_path_safe

    def fail_source(path):
        if Path(path) == source:
            raise OSError("simulated removal failure")
        return original_remove(path)

    monkeypatch.setattr(cleanup, "_remove_path_safe", fail_source)

    def stop(pids, home_arg, warnings):
        warnings.append("gateway stopped")
        return [123]

    result = migrate_from_source(
        hermes_home=home,
        delete_checkout=True,
        bundle_commit=tip,
        platform="linux",
        stop_pids_fn=stop,
    )
    assert result.ok is False
    assert result.status == "failed"
    assert result.deleted_checkout is False
    assert result.stopped_pids == (123,)
    assert "partially removed" in (result.error or "")
    assert "not a verified fallback" in (result.error or "")
    assert any("simulated removal failure" in warning for warning in result.warnings)
    assert source.exists()


def test_late_profile_scan_failure_reports_handoff_and_refuses_cleanly(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from hermes_cli.bundle_migration import cleanup, service_handoff
    from hermes_cli.bundle_migration.models import SourceServiceRef
    import gateway.status as gateway_status

    home = tmp_path / "home"
    source, _ = _clean_managed_checkout(home)
    inspection = SimpleNamespace(
        found=True,
        source_root=str(source),
        hermes_home=str(home),
        services=(
            SourceServiceRef(kind="systemd_user", profile="default", identifier="hermes-gateway", path=None),
        ),
        running_gateway_pids=(4242,),
        running_gateway_start_times=((4242, 100.0),),
        running_gateway_allowed_roots=(),
        downgrade_risk=SimpleNamespace(reasons=(), warning=None),
        git=None,
        can_delete_checkout=False,
        live_work_units=(),
        warnings=(),
        cli_shims=(),
        gui_leftovers=(),
        stale_install_keys=(),
    )
    monkeypatch.setattr(cleanup, "inspect_source_install", lambda *args, **kwargs: inspection)
    monkeypatch.setattr(cleanup, "is_valid_source_checkout", lambda *args, **kwargs: True)
    monkeypatch.setattr(gateway_status, "_pid_exists", lambda pid: True)
    monkeypatch.setattr(gateway_status, "get_process_start_time", lambda pid: 100.0)
    monkeypatch.setattr(service_handoff, "_verify_live_pid_matches_any_source", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        gateway_status,
        "terminate_pid",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not signal")),
    )
    home.mkdir(parents=True, exist_ok=True)
    enabled: list[tuple[str, bool]] = []

    def remove_service_and_break_profiles(_svc, _platform, _warnings):
        # Cause the real profile enumeration in _write_planned_stop_markers to fail closed.
        (home / "profiles").symlink_to(tmp_path / "elsewhere")
        return True

    result = migrate_from_source(
        hermes_home=home,
        delete_checkout=False,
        require_compatible_switch=True,
        remove_service_fn=remove_service_and_break_profiles,
        reregister_service_fn=lambda *args, **kwargs: True,
        enable_service_fn=lambda profile, is_system, _home: (enabled.append((profile, is_system)) or True),
        platform="linux",
    )
    assert result.ok is False
    assert result.status == "refused"
    assert result.removed_services == ("systemd_user:hermes-gateway",)
    assert result.reregistered_services == ("default",)
    assert result.stopped_pids == ()
    assert any("Could not enumerate hgnull profiles" in warning for warning in result.warnings)
    assert any("refusing to signal them" in warning for warning in result.warnings)
    assert "could not stop source gateway PID(s): 4242" in (result.error or "")
    assert enabled == []
    assert source.exists()


def test_stop_source_gateway_pids_resolves_marker_destinations_before_signaling(tmp_path, monkeypatch):
    from hermes_cli.bundle_migration import service_handoff
    import gateway.status as gateway_status

    home = tmp_path / "home"
    home.mkdir()
    (home / "gateway.lock").write_text("", encoding="utf-8")
    alive = {501, 502}
    terminate_calls: list[int] = []
    home_calls: list[Path] = []
    monkeypatch.setattr(gateway_status, "get_process_start_time", lambda pid: 100.0)
    monkeypatch.setattr(gateway_status, "_pid_exists", lambda pid: pid in alive)
    monkeypatch.setattr(service_handoff, "_verify_live_pid_matches_any_source", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        service_handoff,
        "_live_profile_homes",
        lambda hermes_home: (home_calls.append(hermes_home), [("default", home)])[1],
    )

    def terminate(pid, **kwargs):
        terminate_calls.append(pid)
        alive.discard(pid)

    monkeypatch.setattr(gateway_status, "terminate_pid", terminate)
    warnings: list[str] = []
    stopped = service_handoff._stop_source_gateway_pids(
        (501, 502),
        home,
        warnings,
        platform="linux",
        expected_start_times={501: 100.0, 502: 100.0},
    )
    assert home_calls == [home]
    assert terminate_calls == [501, 502]
    assert stopped == [501, 502]
    assert warnings == []


def test_stop_source_gateway_pids_refuses_if_start_time_changes_before_signal(tmp_path, monkeypatch):
    from hermes_cli.bundle_migration import service_handoff
    import gateway.status as gateway_status

    home = tmp_path / "home"
    home.mkdir()
    (home / "gateway.lock").write_text("", encoding="utf-8")
    terminate_calls: list[int] = []
    starts = iter([100.0, 200.0])
    monkeypatch.setattr(gateway_status, "get_process_start_time", lambda pid: next(starts))
    monkeypatch.setattr(gateway_status, "_pid_exists", lambda pid: True)
    monkeypatch.setattr(service_handoff, "_verify_live_pid_matches_any_source", lambda *args, **kwargs: True)
    monkeypatch.setattr(service_handoff, "_live_profile_homes", lambda hermes_home: [("default", home)])
    monkeypatch.setattr(gateway_status, "terminate_pid", lambda pid, **kwargs: terminate_calls.append(pid))
    warnings: list[str] = []
    stopped = service_handoff._stop_source_gateway_pids(
        (501,),
        home,
        warnings,
        platform="linux",
        expected_start_times={501: 100.0},
    )
    assert terminate_calls == []
    assert stopped == []
    assert any("start time changed before stop" in warning for warning in warnings)


def test_stop_source_gateway_pids_counts_gateway_exit_during_recheck_as_stopped(tmp_path, monkeypatch):
    from hermes_cli.bundle_migration import service_handoff
    import gateway.status as gateway_status

    home = tmp_path / "home"
    home.mkdir()
    (home / "gateway.lock").write_text("", encoding="utf-8")
    terminate_calls: list[int] = []
    starts = iter([100.0, None])
    exists = iter([True, False])
    monkeypatch.setattr(gateway_status, "get_process_start_time", lambda pid: next(starts))
    monkeypatch.setattr(gateway_status, "_pid_exists", lambda pid: next(exists))
    monkeypatch.setattr(service_handoff, "_verify_live_pid_matches_any_source", lambda *args, **kwargs: True)
    monkeypatch.setattr(service_handoff, "_live_profile_homes", lambda hermes_home: [("default", home)])
    monkeypatch.setattr(gateway_status, "terminate_pid", lambda pid, **kwargs: terminate_calls.append(pid))
    warnings: list[str] = []
    stopped = service_handoff._stop_source_gateway_pids(
        (501,),
        home,
        warnings,
        platform="linux",
        expected_start_times={501: 100.0},
    )
    assert terminate_calls == []
    assert stopped == [501]
    assert warnings == []


def test_stop_source_gateway_pids_withholds_signal_if_planned_stop_marker_write_fails(tmp_path, monkeypatch):
    from hermes_cli.bundle_migration import service_handoff
    import gateway.status as gateway_status

    home = tmp_path / "home"
    home.mkdir()
    (home / "gateway.lock").write_text("", encoding="utf-8")
    terminate_calls: list[int] = []
    monkeypatch.setattr(gateway_status, "get_process_start_time", lambda pid: 100.0)
    monkeypatch.setattr(gateway_status, "_pid_exists", lambda pid: True)
    monkeypatch.setattr(service_handoff, "_verify_live_pid_matches_any_source", lambda *args, **kwargs: True)
    monkeypatch.setattr(service_handoff, "_live_profile_homes", lambda hermes_home: [("default", home)])
    monkeypatch.setattr(gateway_status, "_write_marker", lambda *args, **kwargs: False)
    monkeypatch.setattr(gateway_status, "terminate_pid", lambda pid, **kwargs: terminate_calls.append(pid))
    warnings: list[str] = []
    stopped = service_handoff._stop_source_gateway_pids(
        (501,),
        home,
        warnings,
        platform="linux",
        expected_start_times={501: 100.0},
    )
    assert terminate_calls == []
    assert stopped == []
    assert any("Could not record planned-stop marker for gateway PID 501" in warning for warning in warnings)


def test_stop_source_gateway_pids_observes_exit_after_partial_marker_failure(tmp_path, monkeypatch):
    from hermes_cli.bundle_migration import service_handoff
    import gateway.status as gateway_status

    home = tmp_path / "home"
    home.mkdir()
    (home / "gateway.lock").write_text("", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    (work / "gateway.lock").write_text("", encoding="utf-8")
    terminate_calls: list[int] = []
    real_write_marker = gateway_status._write_marker
    marker_name = gateway_status._PLANNED_STOP_MARKER_FILENAME
    monkeypatch.setattr(gateway_status, "get_process_start_time", lambda pid: 100.0)
    monkeypatch.setattr(
        gateway_status,
        "_pid_exists",
        lambda pid: not (home / marker_name).exists(),
    )
    monkeypatch.setattr(service_handoff, "_verify_live_pid_matches_any_source", lambda *args, **kwargs: True)
    monkeypatch.setattr(service_handoff, "_live_profile_homes", lambda hermes_home: [("default", home), ("work", work)])

    def fail_work_marker(path, record):
        if path.parent == work:
            return False
        return real_write_marker(path, record)

    monkeypatch.setattr(gateway_status, "_write_marker", fail_work_marker)
    monkeypatch.setattr(gateway_status, "terminate_pid", lambda pid, **kwargs: terminate_calls.append(pid))
    warnings: list[str] = []
    stopped = service_handoff._stop_source_gateway_pids(
        (501,),
        home,
        warnings,
        platform="linux",
        expected_start_times={501: 100.0},
    )
    assert (home / marker_name).exists()
    assert not (work / marker_name).exists()
    assert terminate_calls == []
    assert stopped == [501]
    assert any("Could not record planned-stop marker for gateway PID 501" in warning for warning in warnings)


def test_stop_source_gateway_pids_force_stops_after_successful_marker_publication(tmp_path, monkeypatch):
    from hermes_cli.bundle_migration import service_handoff
    import gateway.status as gateway_status

    home = tmp_path / "home"
    home.mkdir()
    (home / "gateway.lock").write_text("", encoding="utf-8")
    alive = {501}
    terminate_calls: list[tuple[int, bool]] = []
    monkeypatch.setattr(service_handoff, "_STOP_GRACE_S", 0.01)
    monkeypatch.setattr(service_handoff, "_STOP_FORCE_S", 0.05)
    monkeypatch.setattr(gateway_status, "get_process_start_time", lambda pid: 100.0)
    monkeypatch.setattr(gateway_status, "_pid_exists", lambda pid: pid in alive)
    monkeypatch.setattr(service_handoff, "_verify_live_pid_matches_any_source", lambda *args, **kwargs: True)
    monkeypatch.setattr(service_handoff, "_live_profile_homes", lambda hermes_home: [("default", home)])

    def terminate(pid, **kwargs):
        force = bool(kwargs.get("force"))
        terminate_calls.append((pid, force))
        if force:
            alive.discard(pid)

    monkeypatch.setattr(gateway_status, "terminate_pid", terminate)
    warnings: list[str] = []
    stopped = service_handoff._stop_source_gateway_pids(
        (501,),
        home,
        warnings,
        platform="linux",
        expected_start_times={501: 100.0},
    )
    assert terminate_calls == [(501, False), (501, True)]
    assert stopped == [501]
    assert warnings == []


def test_default_reregister_service_disables_boot_activation_until_enabled(tmp_path, monkeypatch):
    from hermes_cli.bundle_migration import service_handoff

    commands: list[list[str]] = []

    class Completed:
        returncode = 0

    monkeypatch.setattr(
        service_handoff.subprocess,
        "run",
        lambda cmd, **kwargs: (commands.append(list(cmd)), Completed())[1],
    )
    assert service_handoff._default_reregister_service("default", system=False, hermes_home=tmp_path)
    assert "--no-start-on-login" in commands[-1]
    assert "--no-start-now" in commands[-1]
    assert "--start-on-login" not in commands[-1]
    assert service_handoff._default_enable_service("default", False, tmp_path)
    assert "--start-on-login" in commands[-1]
    assert "--no-start-on-login" not in commands[-1]


def test_switch_only_with_known_compatibility_risk_succeeds_when_risk_is_unchanged(tmp_path, monkeypatch):
    from contextlib import closing
    from hermes_cli.bundle_migration import git_safety

    home = tmp_path / "home"
    source, tip = _clean_managed_checkout(home)
    monkeypatch.setattr(git_safety, "_bundle_schema_version", lambda: 10)
    with closing(sqlite3.connect(home / "state.db")) as db, db:
        db.execute("CREATE TABLE schema_version (version INTEGER)")
        db.execute("INSERT INTO schema_version VALUES (11)")

    inspection = inspect_source_install(home, bundle_commit=tip)
    assert "state_db_schema_newer" in inspection.downgrade_risk.reasons
    assert source.exists()

    result = migrate_from_source(
        hermes_home=home,
        delete_checkout=False,
        bundle_commit=tip,
        platform="linux",
    )
    assert result.ok is True
    assert result.status == "switched_only"
    assert source.exists()


def _clean_managed_checkout(home: Path) -> tuple[Path, str]:
    source = home / "hgnull"
    _init_source_repo(source)
    (source / "gnull-contract.json").write_text(json.dumps({"name": "hgnull", "envPrefix": "HGNULL"}))
    _git(source, "add", "gnull-contract.json")
    _git(source, "commit", "-m", "managed checkout")
    tip = _git(source, "rev-parse", "HEAD")
    _git(source, "update-ref", "refs/remotes/origin/main", tip)
    (source / ".git" / "FETCH_HEAD").write_text(
        f"{tip}\t\tbranch 'main' of https://github.com/heuraxiom/hgnull\n"
    )
    return source, tip


def test_inaccessible_profiles_blocks_checkout_deletion(tmp_path, monkeypatch):
    from contextlib import closing
    from hermes_cli.bundle_migration import git_safety

    home = tmp_path / "home"
    source, tip = _clean_managed_checkout(home)
    monkeypatch.setattr(git_safety, "_bundle_schema_version", lambda: 10)
    profiles_dir = home / "profiles"
    work = profiles_dir / "work"
    work.mkdir(parents=True)
    with closing(sqlite3.connect(work / "state.db")) as db, db:
        db.execute("CREATE TABLE schema_version (version INTEGER)")
        db.execute("INSERT INTO schema_version VALUES (10)")
    assert inspect_source_install(home, bundle_commit=tip).can_delete_checkout

    original_iterdir = Path.iterdir

    def deny_profiles(self):
        if self == profiles_dir:
            raise PermissionError("profile listing denied")
        return original_iterdir(self)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "iterdir", deny_profiles)
        inspection = inspect_source_install(home, bundle_commit=tip)
        assert not inspection.can_delete_checkout
        assert "profile_compatibility_unverified" in inspection.downgrade_risk.reasons
        assert "shared_checkout" not in inspection.git.keep_reasons
        result = migrate_from_source(hermes_home=home, delete_checkout=True, bundle_commit=tip)
        assert result.status == "refused"
        assert "profile_compatibility_unverified" in (result.error or "")
        assert source.exists()

    # An unreadable profile identity marker must also leave enumeration incomplete.
    original_lstat = os.lstat
    denied_marker = work / "state.db"

    def deny_marker(path, *args, **kwargs):
        if Path(path) == denied_marker:
            raise PermissionError("profile marker denied")
        return original_lstat(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "lstat", deny_marker)
        inspection = inspect_source_install(home, bundle_commit=tip)
        assert not inspection.can_delete_checkout
        assert "profile_compatibility_unverified" in inspection.downgrade_risk.reasons


def test_other_home_keeps_shared_checkout_until_retired(tmp_path, monkeypatch):
    from hermes_cli import install_state
    from hermes_cli.bundle_migration import git_safety

    home = tmp_path / ".hgnull"
    other = tmp_path / ".hgnull-work"
    other.mkdir()
    (other / "config.yaml").write_text("_config_version: 1\n", encoding="utf-8")
    source, tip = _clean_managed_checkout(home)
    monkeypatch.setattr(git_safety, "_bundle_schema_version", lambda: 10)
    places = install_state.Places(
        markers=(tmp_path / "machine-marker",),
        sources=(lambda: iter((home, other)),),
    )
    monkeypatch.setattr(install_state, "machine_places", lambda: places)

    state = inspect_git_state(source, hermes_home=home, git_cmd="git")
    assert "shared_checkout" in state.keep_reasons
    assert not state.safe_to_delete
    inspection = inspect_source_install(home, bundle_commit=tip)
    assert not inspection.can_delete_checkout
    assert any("shared with another hgnull home" in warning for warning in inspection.warnings)
    result = migrate_from_source(hermes_home=home, delete_checkout=True, bundle_commit=tip)
    assert result.status == "refused"
    assert "shared_checkout" in (result.error or "")
    assert source.exists()

    (other / "config.yaml").unlink()
    other.rmdir()
    assert inspect_source_install(home, bundle_commit=tip).can_delete_checkout


def test_other_home_roots_skip_retired_profiles_and_keep_linked_homes(tmp_path, monkeypatch):
    from hermes_cli import install_state
    from hermes_cli.bundle_migration import git_safety

    home = tmp_path / ".hgnull"
    profiles = home / "profiles"
    retired = profiles / "retired"
    retired.mkdir(parents=True)
    (retired / "config.yaml").write_text("_config_version: 1\n", encoding="utf-8")
    external = tmp_path / "external-profile"
    external.mkdir()
    (external / "config.yaml").write_text("_config_version: 1\n", encoding="utf-8")
    deep = external / "child"
    deep.mkdir()
    (deep / "config.yaml").write_text("_config_version: 1\n", encoding="utf-8")
    (profiles / "linked").symlink_to(external)
    nested = home / "nested-home"
    nested.mkdir()
    (nested / "config.yaml").write_text("_config_version: 1\n", encoding="utf-8")
    source, _tip = _clean_managed_checkout(home)
    monkeypatch.setattr(git_safety, "_bundle_schema_version", lambda: 10)

    monkeypatch.setattr(
        install_state,
        "machine_places",
        lambda: install_state.Places(
            markers=(tmp_path / "machine-marker",),
            sources=(lambda: iter((home, retired)),),
        ),
    )
    state = inspect_git_state(source, hermes_home=home, git_cmd="git")
    assert "shared_checkout" not in state.keep_reasons
    assert state.safe_to_delete

    monkeypatch.setattr(
        install_state,
        "machine_places",
        lambda: install_state.Places(
            markers=(tmp_path / "machine-marker",),
            sources=(lambda: iter((home, profiles / "linked")),),
        ),
    )
    state = inspect_git_state(source, hermes_home=home, git_cmd="git")
    assert "shared_checkout" in state.keep_reasons
    assert not state.safe_to_delete

    monkeypatch.setattr(
        install_state,
        "machine_places",
        lambda: install_state.Places(
            markers=(tmp_path / "machine-marker",),
            sources=(lambda: iter((home, profiles / "linked" / "child")),),
        ),
    )
    state = inspect_git_state(source, hermes_home=home, git_cmd="git")
    assert "shared_checkout" in state.keep_reasons
    assert not state.safe_to_delete

    monkeypatch.setattr(
        install_state,
        "machine_places",
        lambda: install_state.Places(
            markers=(tmp_path / "machine-marker",),
            sources=(lambda: iter((home, nested)),),
        ),
    )
    state = inspect_git_state(source, hermes_home=home, git_cmd="git")
    assert "shared_checkout" in state.keep_reasons
    assert not state.safe_to_delete


def test_cli_reports_stopped_gateway_and_recovery_after_refusal(tmp_path, monkeypatch, capsys):
    from hermes_cli.bundle_migration import cli
    from hermes_cli.bundle_migration.models import MigrationResult

    source = tmp_path / "home" / "hgnull"
    source.mkdir(parents=True)
    result = MigrationResult(
        ok=False,
        status="refused",
        source_root=str(source),
        deleted_checkout=False,
        stopped_pids=(123,),
        removed_services=("systemd_user:hermes-gateway",),
        error="Source checkout retained. state_db_schema_newer",
    )
    monkeypatch.setattr(cli, "migrate_from_source", lambda **kwargs: result)
    args = SimpleNamespace(
        source_root=str(source),
        migrate_from_source=None,
        keep_checkout=False,
        force_stop=False,
        no_reregister_service=False,
        yes=True,
        dry_run=False,
        json=False,
        running_app_path=None,
        bundle_version=None,
        bundle_commit=None,
        bundle_commit_date=None,
        command=None,
        inspect_source_migration=False,
    )
    assert cli.cleanup_source_install_cli(args) == 1
    err = capsys.readouterr().err
    assert "Stopped source gateway process(es): 123." in err
    assert "Removed source service(s): systemd_user:hermes-gateway." in err
    assert "Restart a compatible gateway" in err
    assert ".venv/bin/hgnull gateway start" in err

    reregistered = MigrationResult(
        ok=False,
        status="refused",
        source_root=str(source),
        deleted_checkout=False,
        stopped_pids=(456,),
        removed_services=("systemd_user:hermes-gateway",),
        reregistered_services=("default",),
        error="Source checkout retained. profile_compatibility_unverified",
    )
    monkeypatch.setattr(cli, "migrate_from_source", lambda **kwargs: reregistered)
    assert cli.cleanup_source_install_cli(args) == 1
    err = capsys.readouterr().err
    assert "Re-registered service(s): default." in err
    assert "re-registered service(s) target the bundled runtime" in err
    assert ".venv/bin/hgnull gateway start" not in err


def test_semver_version_comparison() -> None:
    assert compare_versions("0.25.0", "0.24.0") == 1
    assert compare_versions("0.24.0", "0.25.0") == -1
    assert compare_versions("0.25.0", "0.25.0") == 0
    assert compare_versions("0.25.0-rc.1", "0.25.0") == -1
    assert compare_versions("0.25.0-rc.10", "0.25.0-rc.2") == 1
    assert compare_versions("v0.26.0", "0.25.0") == 1
    assert compare_versions("not-a-version", "0.25.0") is None



def test_clean_official_source_full_migration_preserves_data_and_local_bin_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    bundle_root = _fake_bundle_root(tmp_path)
    source_root = hermes_home / "hermes-agent"
    _init_source_repo(source_root, version="0.24.0")

    # User data that MUST survive untouched.
    (hermes_home / ".env").write_text("OPENAI_API_KEY=sk-test\n", encoding="utf-8")
    (hermes_home / "skills").mkdir()
    (hermes_home / "skills" / "custom.md").write_text("# Keep me\n", encoding="utf-8")
    from pm.environments import install_key

    old_sha16 = install_key(source_root)
    (hermes_home / "config.yaml").write_text(
        "# User comment must survive\n"
        "model:\n  provider: nous\n"
        "update:\n  installs:\n"
        f"    {old_sha16}:\n      path: '{source_root}'\n      channel: stable\n"
        "    deadbeef12345678:\n      path: '/other/install'\n      channel: main\n",
        encoding="utf-8",
    )

    # Electron userData must survive untouched.
    userdata = fake_home / ".config" / "Hermes"
    userdata.mkdir(parents=True)
    (userdata / "connections.json").write_text('{"keep": true}\n', encoding="utf-8")

    # Source CLI shim + bundle CLI symlink sibling (bundle symlink MUST stay).
    local_bin = fake_home / ".local" / "bin"
    local_bin.mkdir(parents=True)
    source_shim = local_bin / "hermes"
    source_shim.write_text(f'#!/bin/sh\nexec "{source_root}/.hermes/bin/hermes" "$@"\n', encoding="utf-8")
    bundle_cmd = bundle_root.parent / "bin" / "hermes-acp"
    bundle_cmd.parent.mkdir(parents=True, exist_ok=True)
    bundle_cmd.write_text("#!/bin/sh\n", encoding="utf-8")
    bundle_link = local_bin / "hermes-acp"
    bundle_link.symlink_to(bundle_cmd)

    # Shell rc with BOTH ~/.local/bin (MUST stay) and explicit source checkout PATH (stripped).
    bashrc = fake_home / ".bashrc"
    bashrc.write_text(
        'export PATH="$HOME/.local/bin:$PATH"\n'
        f'export PATH="{source_root}/venv/bin:$PATH"\n',
        encoding="utf-8",
    )

    # Source-owned systemd user unit + source desktop entry + build stamp.
    unit_dir = fake_home / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True)
    unit_file = unit_dir / "hermes-gateway.service"
    unit_file.write_text(f"[Service]\nExecStart={source_root}/.hermes/bin/hermes gateway run\n", encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake_home / ".config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(fake_home / ".local" / "share"))

    desktop_dir = fake_home / ".local" / "share" / "applications"
    desktop_dir.mkdir(parents=True)
    src_desktop = desktop_dir / "com.nousresearch.hermes.desktop"
    src_desktop.write_text(f"[Desktop Entry]\nExec={source_root}/apps/desktop/release/hermes\n", encoding="utf-8")
    (hermes_home / "desktop-build-stamp.json").write_text("{}\n", encoding="utf-8")

    removed_svcs: list[str] = []
    reregistered: list[tuple[str, bool]] = []

    def fake_remove_svc(svc, _plat, _warn):
        removed_svcs.append(svc.identifier)
        if svc.path:
            Path(svc.path).unlink(missing_ok=True)
        return True

    def fake_reregister(profile: str, is_system: bool, _home: Path) -> bool:
        reregistered.append((profile, is_system))
        return True

    result = migrate_from_source(
        hermes_home=hermes_home,
        running_bundle_root=bundle_root,
        delete_checkout=True,
        bundle_version="0.25.0",
        platform="linux",
        stop_pids_fn=lambda pids, _h, _w: list(pids),
        remove_service_fn=fake_remove_svc,
        reregister_service_fn=fake_reregister,
    )

    assert result.ok is True
    assert result.status == "migrated"
    assert result.deleted_checkout is True
    assert not source_root.exists()
    assert not source_shim.exists()
    assert bundle_link.is_symlink()  # bundle CLI symlink untouched
    assert not unit_file.exists()
    assert removed_svcs == ["hermes-gateway"]
    assert reregistered == [("default", False)]
    assert not src_desktop.exists()
    assert not (hermes_home / "desktop-build-stamp.json").exists()

    # ~/.local/bin stays on PATH; source-checkout PATH line removed.
    rc_text = bashrc.read_text(encoding="utf-8")
    assert "$HOME/.local/bin" in rc_text
    assert str(source_root) not in rc_text

    # User data, comments, sibling install record, and Electron userData preserved.
    cfg_text = (hermes_home / "config.yaml").read_text(encoding="utf-8")
    assert "# User comment must survive" in cfg_text
    assert old_sha16 not in cfg_text
    assert "deadbeef12345678" in cfg_text
    assert (hermes_home / ".env").read_text(encoding="utf-8") == "OPENAI_API_KEY=sk-test\n"
    assert (hermes_home / "skills" / "custom.md").exists()
    assert (userdata / "connections.json").exists()



@pytest.mark.parametrize("dirty_kind", ["dirty_file", "unpushed_commit", "unpushed_branch", "fork_remote", "custom_path"])
def test_unsafe_source_checkouts_refuse_deletion_but_allow_switch_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dirty_kind: str
) -> None:
    fake_home, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    bundle_root = _fake_bundle_root(tmp_path)

    if dirty_kind == "custom_path":
        source_root = fake_home / "Projects" / "my-hermes"
        _init_source_repo(source_root)
        local_bin = fake_home / ".local" / "bin"
        local_bin.mkdir(parents=True)
        (local_bin / "hermes").write_text(f'#!/bin/sh\nexec "{source_root}/.hermes/bin/hermes" "$@"\n', encoding="utf-8")
    else:
        source_root = hermes_home / "hermes-agent"
        origin = (
            "https://github.com/alice/hgnull.git"
            if dirty_kind == "fork_remote"
            else "https://github.com/heuraxiom/hgnull.git"
        )
        _init_source_repo(source_root, origin_url=origin)
        if dirty_kind == "dirty_file":
            (source_root / "untracked.txt").write_text("wip\n", encoding="utf-8")
        elif dirty_kind == "unpushed_commit":
            (source_root / "local.txt").write_text("local commit\n", encoding="utf-8")
            _git(source_root, "add", "local.txt")
            _git(source_root, "commit", "-m", "unpushed")
        elif dirty_kind == "unpushed_branch":
            _git(source_root, "checkout", "-b", "experiment")
            (source_root / "exp.txt").write_text("experiment\n", encoding="utf-8")
            _git(source_root, "add", "exp.txt")
            _git(source_root, "commit", "-m", "branch commit")
            _git(source_root, "checkout", "main")

    inspection = inspect_source_install(hermes_home, running_bundle_root=bundle_root, platform="linux")
    assert inspection.found is True
    assert inspection.can_delete_checkout is False
    assert inspection.git is not None and not inspection.git.safe_to_delete

    # Deletion MUST be refused fail-closed.
    refused = migrate_from_source(
        hermes_home=hermes_home,
        running_bundle_root=bundle_root,
        delete_checkout=True,
        platform="linux",
    )
    assert refused.ok is False
    assert refused.status == "refused"
    assert source_root.exists()

    # Switch-over only (delete_checkout=False) succeeds and keeps the repo untouched.
    switched = migrate_from_source(
        hermes_home=hermes_home,
        running_bundle_root=bundle_root,
        delete_checkout=False,
        platform="linux",
    )
    assert switched.ok is True
    assert switched.status == "switched_only"
    assert switched.deleted_checkout is False
    assert source_root.exists()



def test_sealed_steward_without_git_is_never_detected_or_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    bundle_root = _fake_bundle_root(tmp_path)

    sealed = hermes_home / "hermes-agent"
    (sealed / "hermes_cli").mkdir(parents=True)
    (sealed / "hermes_cli" / "__init__.py").write_text("", encoding="utf-8")
    (sealed / "install-stamp.json").write_text(
        json.dumps({"distribution": "nix", "updateMechanism": "external"}),
        encoding="utf-8",
    )

    inspection = inspect_source_install(hermes_home, running_bundle_root=bundle_root, platform="linux")
    assert inspection.found is False
    assert sealed.exists()



def test_downgrade_and_schema_guard_warns_when_source_or_db_is_newer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    source_root = hermes_home / "hermes-agent"
    first_commit = _init_source_repo(source_root, version="0.24.0")

    # Advance source checkout ahead of bundle commit.
    (source_root / "ahead.txt").write_text("ahead\n", encoding="utf-8")
    _git(source_root, "add", "ahead.txt")
    _git(source_root, "commit", "-m", "ahead of release")
    git_state = inspect_git_state(source_root, hermes_home=hermes_home)

    risk_commit = assess_downgrade_risk(
        source_root,
        hermes_home,
        source_git=git_state,
        bundle_version="0.24.0",
        bundle_commit=first_commit,
    )
    assert risk_commit.newer_than_bundle is True
    assert "source_commit_ahead" in risk_commit.reasons
    assert risk_commit.warning is not None

    # Seed state.db with a schema version strictly higher than bundle's SCHEMA_VERSION.
    db_path = hermes_home / "state.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("CREATE TABLE schema_version (version INTEGER)")
        conn.execute("INSERT INTO schema_version (version) VALUES (999)")
        conn.commit()
    finally:
        conn.close()

    risk_schema = assess_downgrade_risk(
        source_root,
        hermes_home,
        source_git=git_state,
        bundle_version="0.25.0",
    )
    assert risk_schema.schema_newer is True
    assert "state_db_schema_newer" in risk_schema.reasons
    assert "schema v999" in (risk_schema.warning or "")



def test_macos_gui_leftover_removes_source_app_but_never_bundled_or_running_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    bundle_root = _fake_bundle_root(tmp_path)
    source_root = hermes_home / "hermes-agent"
    _init_source_repo(source_root)

    user_apps = fake_home / "Applications"
    user_apps.mkdir()

    source_app = user_apps / "Hermes.app"
    (source_app / "Contents" / "Resources").mkdir(parents=True)
    (source_app / "Contents" / "Resources" / "install-stamp.json").write_text(
        json.dumps({"payload": "bootstrap", "updateMechanism": "self"}),
        encoding="utf-8",
    )

    result = migrate_from_source(
        hermes_home=hermes_home,
        running_bundle_root=bundle_root,
        running_app_path=bundle_root.parents[3],
        delete_checkout=False,
        platform="darwin",
    )
    assert result.ok is True
    assert not source_app.exists()
    assert bundle_root.exists()

    # If ~/Applications/Hermes.app is actually a bundled app, it MUST NOT be removed.
    bundled_copy = user_apps / "Hermes.app"
    (bundled_copy / "Contents" / "Resources" / "agent-payload").mkdir(parents=True)
    res2 = migrate_from_source(
        hermes_home=hermes_home,
        running_bundle_root=bundle_root,
        delete_checkout=False,
        platform="darwin",
    )
    assert res2.ok is True
    assert bundled_copy.exists()



def test_windows_dangling_source_shims_detected_and_cleaned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    bundle_root = _fake_bundle_root(tmp_path)
    missing_checkout = hermes_home / "hermes-agent"
    bin_dir = hermes_home / "bin"
    bin_dir.mkdir()
    cmd_shim = bin_dir / "hermes.cmd"
    cmd_shim.write_text(
        f'@echo off\r\n"C:\\python.exe" -I -c "sys.path.insert(0, \'{missing_checkout}\')" %*\r\n',
        encoding="utf-8",
    )

    inspection = inspect_source_install(hermes_home, running_bundle_root=bundle_root, platform="win32")
    assert inspection.found is False
    assert str(cmd_shim) in inspection.dangling_shims

    cleaned = migrate_from_source(hermes_home=hermes_home, running_bundle_root=bundle_root, platform="win32")
    assert cleaned.ok is True
    assert cleaned.status == "cleaned_dangling_shims"
    assert not cmd_shim.exists()



def test_cli_migrate_from_source_bypasses_bundled_steward_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    (hermes_home / "config.yaml").write_text("model: test\n", encoding="utf-8")
    (hermes_home / ".env").write_text("OPENROUTER_API_KEY=secret\n", encoding="utf-8")
    source_root = hermes_home / "hermes-agent"
    _init_source_repo(source_root)

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "hermes_cli.bundle_migration",
            "inspect",
            "--json",
            "--bundle-version",
            "0.25.0",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env={
            "PATH": str(Path(sys.executable).parent) + ":/usr/bin:/bin",
            "HOME": str(hermes_home.parent),
            "HGNULL_HOME": str(hermes_home),
            "HGNULL_DISABLE_LAZY_INSTALLS": "1",
        },
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["found"] is True
    assert data["can_delete_checkout"] is True
    assert Path(data["source_root"]).resolve() == source_root.resolve()

    # Now exercise `hermes uninstall --migrate-from-source <path> --yes --json` via hermes_cli.main
    # even while the active runtime is a sealed bundled install (where plain `uninstall` refuses).
    from hermes_cli import uninstall as uninstall_mod

    bundle_root = _fake_bundle_root(tmp_path)
    monkeypatch.setattr(uninstall_mod, "project_root_str", lambda: str(bundle_root))
    assert uninstall_mod.code_removal_refusal() is not None

    from hermes_cli.main import main as hermes_main

    import io
    from contextlib import redirect_stdout

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "hermes",
            "uninstall",
            "--migrate-from-source",
            str(source_root),
            "--no-reregister-service",
            "--yes",
            "--json",
        ],
    )
    buf = io.StringIO()
    with redirect_stdout(buf):
        hermes_main()
    mig = json.loads(buf.getvalue())
    assert mig["ok"] is True
    assert mig["status"] == "migrated"
    assert mig["deleted_checkout"] is True
    assert not source_root.exists()
    assert (hermes_home / "config.yaml").exists()
    assert (hermes_home / ".env").exists()



def test_dry_run_preview_does_not_delete_checkout_even_with_yes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    from contextlib import redirect_stdout
    from hermes_cli.main import main as hermes_main

    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    source_root = hermes_home / "hermes-agent"
    _init_source_repo(source_root)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "hermes",
            "uninstall",
            "--migrate-from-source",
            str(source_root),
            "--yes",
            "--dry-run",
            "--json",
        ],
    )
    buf = io.StringIO()
    with redirect_stdout(buf):
        hermes_main()
    preview = json.loads(buf.getvalue())
    assert preview["dry_run"] is True
    assert preview["found"] is True
    assert preview["would_delete_checkout"] is True
    assert source_root.exists(), "--dry-run must never delete the checkout"



def test_cli_migrate_without_yes_requires_confirmation_and_refuses_non_tty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import argparse
    import io
    from contextlib import redirect_stdout
    from hermes_cli.bundle_migration import cleanup_source_install_cli

    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    source_root = hermes_home / "hermes-agent"
    _init_source_repo(source_root)

    args = argparse.Namespace(
        command="migrate",
        source_root=str(source_root),
        migrate_from_source=None,
        inspect_source_migration=False,
        running_app_path=None,
        bundle_version="0.25.0",
        bundle_commit=None,
        bundle_commit_date=None,
        keep_checkout=False,
        force_stop=False,
        no_reregister_service=True,
        yes=False,
        dry_run=False,
        json=True,
    )
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cleanup_source_install_cli(args)
    assert rc == 1
    assert source_root.exists(), "non-interactive CLI without --yes must not delete checkout"
    payload = json.loads(buf.getvalue())
    assert payload["ok"] is False
    assert payload["status"] == "refused"

    # Interactive TTY declining confirmation must also leave the checkout intact.
    args.json = False
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "no")
    rc_declined = cleanup_source_install_cli(args)
    assert rc_declined == 1
    assert source_root.exists()



def test_invalid_explicit_source_root_never_falls_back_to_default_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    bundle_root = _fake_bundle_root(tmp_path)
    default_checkout = hermes_home / "hermes-agent"
    _init_source_repo(default_checkout)
    typo_path = tmp_path / "does-not-exist-hermes"

    insp = inspect_source_install(
        hermes_home,
        explicit_source_root=typo_path,
        running_bundle_root=bundle_root,
        platform="linux",
    )
    assert insp.found is False
    assert insp.source_root is None

    res = migrate_from_source(
        source_root=typo_path,
        hermes_home=hermes_home,
        running_bundle_root=bundle_root,
        delete_checkout=True,
        platform="linux",
    )
    assert res.ok is False
    assert res.status == "refused"
    assert default_checkout.exists(), "default checkout must never be deleted when explicit path is invalid"



def test_gitignored_local_files_block_deletion_while_disposable_caches_allow_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    source_root = hermes_home / "hgnull"
    _init_source_repo(source_root)
    (source_root / ".gitignore").write_text("__pycache__/\n.env\nlocal-notes/\n", encoding="utf-8")
    _git(source_root, "add", ".gitignore")
    _git(source_root, "commit", "-m", "add gitignore")
    sha = _git(source_root, "rev-parse", "HEAD")
    _git(source_root, "update-ref", "refs/remotes/origin/main", sha)

    (source_root / ".git" / "FETCH_HEAD").write_text(
        f"{sha}\t\tbranch 'main' of https://github.com/heuraxiom/hgnull\n"
    )
    # Disposable __pycache__ alone still counts as clean & safe to delete.
    pycache = source_root / "hermes_cli" / "__pycache__"
    pycache.mkdir(parents=True)
    (pycache / "mod.cpython-314.pyc").write_bytes(b"pyc")
    clean_state = inspect_git_state(source_root, hermes_home=hermes_home)
    assert clean_state.safe_to_delete is True

    # Adding a gitignored local file (.env) MUST block automatic deletion.
    (source_root / ".env").write_text("SECRET=keep-me\n", encoding="utf-8")
    dirty_ignored = inspect_git_state(source_root, hermes_home=hermes_home)
    assert dirty_ignored.safe_to_delete is False
    assert "ignored_local_files" in dirty_ignored.keep_reasons



def test_windows_base64_cmd_launcher_is_detected_and_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import base64

    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    bundle_root = _fake_bundle_root(tmp_path)
    source_root = hermes_home / "hermes-agent"
    _init_source_repo(source_root)

    bin_dir = hermes_home / "bin"
    bin_dir.mkdir()
    script_body = f"import sys\nsys.path.insert(0, {str(source_root)!r})\nfrom hermes_cli.main import main\nmain()\n"
    b64 = base64.b64encode(script_body.encode("utf-8")).decode("ascii")
    decode_expr = f"base64.b64decode('{b64}')"
    inline_code = f"import base64;exec({decode_expr})"
    cmd_shim = bin_dir / "hermes.cmd"
    cmd_shim.write_text(
        f'@echo off\r\n"C:\\hermes\\tools\\python.exe" -I -c "{inline_code}" %*\r\n',
        encoding="utf-8",
    )

    insp = inspect_source_install(hermes_home, running_bundle_root=bundle_root, platform="win32")
    assert str(cmd_shim) in insp.cli_shims

    res = migrate_from_source(
        hermes_home=hermes_home,
        running_bundle_root=bundle_root,
        delete_checkout=False,
        platform="win32",
    )
    assert res.ok is True
    assert str(cmd_shim) in res.removed_shims
    assert not cmd_shim.exists()



def test_shell_path_cleanup_preserves_sibling_dirs_and_unrelated_hermes_agent_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    bundle_root = _fake_bundle_root(tmp_path)
    source_root = hermes_home / "hermes-agent"
    _init_source_repo(source_root)

    bashrc = fake_home / ".bashrc"
    bashrc.write_text(
        "\n".join(
            [
                f'export PATH="$HOME/.local/bin:{source_root}/venv/bin:/opt/custom/bin:$PATH"',
                f'export PATH="{source_root}/venv/bin:$PATH"',
                'export PATH="/opt/my-hermes-agent-tools/bin:$PATH"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    res = migrate_from_source(
        hermes_home=hermes_home,
        running_bundle_root=bundle_root,
        delete_checkout=False,
        platform="linux",
    )
    assert res.ok is True
    after = bashrc.read_text(encoding="utf-8")
    assert "$HOME/.local/bin:/opt/custom/bin:$PATH" in after
    assert "/opt/my-hermes-agent-tools/bin:$PATH" in after
    assert str(source_root) not in after



def test_symlinked_managed_checkout_cannot_be_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    bundle_root = _fake_bundle_root(tmp_path)
    external_clone = tmp_path / "external-dev-clone"
    _init_source_repo(external_clone)
    (hermes_home / "hermes-agent").symlink_to(external_clone)

    insp = inspect_source_install(hermes_home, running_bundle_root=bundle_root, platform="linux")
    assert insp.found is True
    assert insp.can_delete_checkout is False
    assert insp.git is not None
    assert "symlinked_checkout" in insp.git.keep_reasons

    refused = migrate_from_source(
        hermes_home=hermes_home,
        running_bundle_root=bundle_root,
        delete_checkout=True,
        platform="linux",
    )
    assert refused.ok is False
    assert refused.status == "refused"
    assert external_clone.exists()



def test_main_checkout_with_attached_worktree_cannot_be_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    source_root = hermes_home / "hermes-agent"
    _init_source_repo(source_root)
    wt_dir = tmp_path / "linked-wt"
    _git(source_root, "worktree", "add", "-b", "wt-branch", str(wt_dir), "HEAD")
    # Update origin ref for wt-branch so unpushed-commits is NOT what triggers refusal.
    sha = _git(source_root, "rev-parse", "HEAD")
    _git(source_root, "update-ref", "refs/remotes/origin/wt-branch", sha)

    state = inspect_git_state(source_root, hermes_home=hermes_home)
    assert state.safe_to_delete is False
    assert "has_linked_worktrees" in state.keep_reasons



def test_unpushed_local_tag_only_commit_blocks_deletion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    source_root = hermes_home / "hermes-agent"
    base_sha = _init_source_repo(source_root)
    # Create a commit retained ONLY by a local tag, then reset main back to origin/main.
    (source_root / "tagged.txt").write_text("important tagged work\n", encoding="utf-8")
    _git(source_root, "add", "tagged.txt")
    _git(source_root, "commit", "-m", "tagged commit")
    _git(source_root, "tag", "v-local-backup")
    _git(source_root, "reset", "--hard", base_sha)

    state = inspect_git_state(source_root, hermes_home=hermes_home)
    assert state.safe_to_delete is False
    assert state.has_unpushed_commits is True
    assert "unpushed_commits" in state.keep_reasons



def test_migration_only_uninstall_flags_rejected_without_migrate_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from hermes_cli.main import main as hermes_main

    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    source_root = hermes_home / "hermes-agent"
    _init_source_repo(source_root)

    monkeypatch.setattr(sys, "argv", ["hermes", "uninstall", "--keep-checkout", "--yes"])
    with pytest.raises(SystemExit) as exc:
        hermes_main()
    assert exc.value.code == 2
    assert "--keep-checkout" in capsys.readouterr().err
    assert source_root.exists()



def test_macos_unidentified_hermes_app_is_never_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hermes_cli.bundle_migration.launchers as launchers_mod

    fake_home, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    source_root = hermes_home / "hermes-agent"
    _init_source_repo(source_root)

    fake_sys_apps = tmp_path / "sys-applications"
    fake_sys_apps.mkdir(exist_ok=True)
    user_apps = fake_home / "Applications"
    user_apps.mkdir()
    unrelated_app = user_apps / "Hermes.app"
    (unrelated_app / "Contents" / "MacOS").mkdir(parents=True)
    (unrelated_app / "Contents" / "MacOS" / "Hermes").write_text("#!/bin/sh\n", encoding="utf-8")

    leftovers = launchers_mod.find_source_gui_leftovers(
        source_root,
        hermes_home,
        platform="darwin",
        mac_applications_dirs=(fake_sys_apps, user_apps),
    )
    assert unrelated_app not in leftovers
    assert launchers_mod._is_source_owned_mac_app(unrelated_app) is False



def test_windows_switch_only_preserves_retained_runtime_path_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hermes_cli.bundle_migration.cleanup import _clean_windows_source_env, _windows_removed_path_dirs
    from hermes_cli import uninstall as uninstall_mod

    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    source_root = hermes_home / "hermes-agent"
    (hermes_home / "bin").mkdir()
    (hermes_home / "bin" / "uv.exe").write_text("retained tool", encoding="utf-8")
    (hermes_home / "git" / "cmd").mkdir(parents=True)

    # Switch-only (checkout & runtimes kept, bin still contains uv.exe): removed_dirs must be empty!
    dirs_switch_only = _windows_removed_path_dirs(
        hermes_home,
        target_root=source_root,
        deleted_checkout=False,
        removed_shims=[str(hermes_home / "bin" / "hermes.cmd")],
        removed_runtimes=[],
    )
    assert dirs_switch_only == []

    # When git IS deleted, only <home>\git\cmd is stripped; <home>\git-extra and <home>\node stay!
    stored_path = (
        f"{hermes_home}\\git\\cmd;{hermes_home}\\git-extra;{hermes_home}\\node;{hermes_home}\\bin"
    )
    written: list[str] = []

    class FakeWinreg:
        @staticmethod
        def QueryValueEx(_key, _name):
            return (stored_path, 2)

        @staticmethod
        def SetValueEx(_key, _name, _res, _typ, value):
            written.append(value)

    def fake_edit(fn, **_kw):
        rem: list[str] = []
        fn(FakeWinreg, object(), rem)
        return rem

    monkeypatch.setattr(uninstall_mod, "_edit_user_environment", fake_edit)
    removed = _clean_windows_source_env(
        hermes_home,
        removed_dirs=[hermes_home / "git"],
        removed_portable_git=False,
    )
    assert removed == [f"{hermes_home}\\git\\cmd"]
    assert written == [f"{hermes_home}\\git-extra;{hermes_home}\\node;{hermes_home}\\bin"]



def test_junction_at_managed_path_blocks_checkout_deletion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hermes_cli.bundle_migration.git_safety as git_safety_mod

    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    source_root = hermes_home / "hermes-agent"
    _init_source_repo(source_root)

    # Simulate a Windows directory junction (not a POSIX symlink, is_junction() == True).
    monkeypatch.setattr(git_safety_mod, "_is_link_or_junction", lambda p: p == source_root)
    state = inspect_git_state(source_root, hermes_home=hermes_home)
    assert state.safe_to_delete is False
    assert "symlinked_checkout" in state.keep_reasons



def test_empty_migrate_from_source_and_zero_commit_date_are_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from hermes_cli.main import main as hermes_main

    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    source_root = hermes_home / "hermes-agent"
    _init_source_repo(source_root)

    # Empty string to --migrate-from-source must NEVER fall through to ordinary uninstall.
    monkeypatch.setattr(sys, "argv", ["hermes", "uninstall", "--migrate-from-source", "", "--yes"])
    with pytest.raises(SystemExit) as exc1:
        hermes_main()
    assert exc1.value.code == 2
    assert "--migrate-from-source" in capsys.readouterr().err
    assert source_root.exists()

    # Explicitly supplied --bundle-commit-date 0 without --migrate-from-source must be rejected too.
    monkeypatch.setattr(sys, "argv", ["hermes", "uninstall", "--bundle-commit-date", "0", "--yes"])
    with pytest.raises(SystemExit) as exc2:
        hermes_main()
    assert exc2.value.code == 2
    assert "--bundle-commit-date" in capsys.readouterr().err
    assert source_root.exists()



def test_module_cli_rejects_empty_source_root_without_deleting_default_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    from contextlib import redirect_stdout
    from hermes_cli.bundle_migration.__main__ import main as module_main

    _, hermes_home = _seed_hermes_home(tmp_path, monkeypatch)
    source_root = hermes_home / "hermes-agent"
    _init_source_repo(source_root)

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = module_main(["migrate", "--source-root", "", "--yes", "--json"])
    assert rc == 2
    payload = json.loads(buf.getvalue())
    assert payload["ok"] is False
    assert payload["status"] == "refused"
    assert source_root.exists(), "empty --source-root must NEVER fall back to deleting default checkout"

