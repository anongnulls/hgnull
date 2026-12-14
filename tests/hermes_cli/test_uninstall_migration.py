"""The migration command must not adopt a sibling checkout, CLI, service, or desktop app."""
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from hermes_cli import uninstall
from hermes_cli.bundle_migration import SourceGitState, inspect_source_install, is_official_origin_url
from tests.hermes_cli.uninstall_test_support import installation, make_app


def _source(home):
    source = home / "hgnull"
    (source / ".git").mkdir(parents=True)
    (source / "hermes_cli").mkdir()
    (source / "hermes_cli/__init__.py").write_text("")
    (source / "gnull-contract.json").write_text(json.dumps({"name": "hgnull", "envPrefix": "HGNULL"}))
    return source


def _dispatch(source, **options):
    uninstall.dispatch_uninstall(
        SimpleNamespace(yes=True, migrate_from_source=str(source), **options),
        require_tty=lambda *a: pytest.fail("unexpected confirmation"),
    )


def test_ownership_requires_fork_remote():
    assert is_official_origin_url("https://github.com/tenignull/hgnull.git")
    assert is_official_origin_url("git@github.com:tenignull/hgnull.git")
    assert not is_official_origin_url("https://github.com/NousResearch/hermes-agent.git")
    assert not is_official_origin_url("https://github.com/someone/hgnull.git")


@pytest.mark.parametrize("reason", ["missing-contract", "other-product", "other-profile", "linked", "current"])
def test_foreign_source_not_adopted(installation, monkeypatch, reason):
    source = _source(installation.user if reason == "other-profile" else installation.home)
    marker = source / "gnull-contract.json"
    if reason == "missing-contract":
        marker.unlink()
    elif reason == "other-product":
        marker.write_text('{"name":"other","envPrefix":"HGNULL"}')
    elif reason == "linked":
        real = installation.user / "outside"
        source.rename(real)
        source.symlink_to(real, target_is_directory=True)
    elif reason == "current":
        monkeypatch.setattr(uninstall, "get_project_root", lambda: source)
    monkeypatch.setattr("hermes_cli.bundle_migration.inspect.inspect_git_state",
                        lambda *a, **k: pytest.fail("unowned source was inspected"))
    assert not inspect_source_install(explicit_source_root=source).found
    with pytest.raises(SystemExit) as exc:
        _dispatch(source, keep_checkout=True)
    assert exc.value.code != 0
    assert (source / "hermes_cli/__init__.py").is_file()
    assert (installation.home / "sessions/current").is_file()


@pytest.mark.parametrize("mode", ["preview", "keep", "unclean", "changed", "confirmed"])
def test_only_verified_targets_are_migrated(installation, monkeypatch, mode):
    source = _source(installation.home)
    home, user = installation.home, installation.user
    git = SourceGitState(
        is_git_repo=True, is_worktree=False, is_clean=True, has_unpushed_commits=False,
        origin_url=None, is_official_origin=True, branch="main", commit="a" * 40,
        commit_date=None, version=None, is_default_managed_path=True, safe_to_delete=True,
    )
    initial = replace(git, safe_to_delete=False) if mode == "unclean" else git
    final = replace(git, commit="b" * 40) if mode == "changed" else git
    monkeypatch.setattr("hermes_cli.bundle_migration.inspect.inspect_git_state", lambda *a, **k: initial)
    monkeypatch.setattr("hermes_cli.bundle_migration.git_safety.inspect_git_state", lambda *a, **k: final)
    monkeypatch.setattr("hermes_cli.bundle_migration.services.discover_source_services_with_foreign",
                        lambda *a, **k: pytest.fail("host services inspected"))
    output = user / "custom-bin"
    output.mkdir()
    link = output / "hgnull"
    link.symlink_to(source / ".venv/bin/hgnull")
    other = output / "hgnull-acp"
    other.symlink_to(installation.project / ".venv/bin/hgnull-acp")
    monkeypatch.setenv("HGNULL_BIN_DIR", str(output))
    app = make_app(user / "Apps", source)
    monkeypatch.setenv("HGNULL_APP_INSTALL_DIR", str(app.parent))
    rc = user / ".zshrc"
    rc.write_text(f'export PATH="{source}/.venv/bin:$PATH"')
    if mode in {"unclean", "changed"}:
        with pytest.raises(SystemExit) as exc:
            _dispatch(source)
        assert exc.value.code != 0
    else:
        _dispatch(source, dry_run=mode == "preview", keep_checkout=mode == "keep")
    assert source.is_dir() is (mode != "confirmed")
    assert other.is_symlink() and (home / "sessions/current").read_text() == "current"
    assert rc.read_text() == f'export PATH="{source}/.venv/bin:$PATH"'
    assert link.is_symlink() is (mode in {"preview", "unclean", "changed"})
    assert app.exists() is (mode in {"preview", "unclean", "changed"})
