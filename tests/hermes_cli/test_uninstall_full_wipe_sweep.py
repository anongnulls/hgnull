"""Refuse foreign profiles and paths redirected through a link before any deletion."""
import pytest

from hermes_cli import uninstall
from tests.hermes_cli.uninstall_test_support import installation


@pytest.mark.parametrize("name", [
    ".hermes", ".hermes/profiles/work", ".claude", ".codex", ".gemini", ".agents",
    ".local/bin", ".config/opencode", "Library/LaunchAgents", ".cache/hermes", ".local/share/hermes",
])
@pytest.mark.parametrize("mode", ["lite", "full", "data", "gui"])
def test_foreign_profile_is_rejected(installation, monkeypatch, name, mode):
    other = installation.user / name
    other.mkdir(parents=True)
    (other / "config.yaml").write_text("_config_version: 1\n")
    (other / "desktop-window").write_text("existing")
    monkeypatch.setenv("HGNULL_HOME", str(other))
    with pytest.raises(SystemExit) as exc:
        uninstall.main(["--mode", mode])
    assert exc.value.code == 1
    assert (other / "config.yaml").read_text() == "_config_version: 1\n"
    assert (other / "desktop-window").read_text() == "existing"


@pytest.mark.parametrize("name", ["cron", "runtime", "gateway.lock", "checkpoints", ".checkpoints.lock"])
@pytest.mark.parametrize("mode", ["full", "data"])
def test_redirected_writer_resource_is_rejected(installation, name, mode):
    foreign = installation.user / "unrelated"
    foreign.mkdir()
    (installation.home / name).symlink_to(foreign, target_is_directory=True)
    with pytest.raises(SystemExit):
        uninstall.main(["--mode", mode])
    assert list(foreign.iterdir()) == []
    assert (installation.home / "config.yaml").exists()


def test_linked_config_does_not_establish_ownership(installation):
    config = installation.home / "config.yaml"
    other = installation.user / "config.yaml"
    config.rename(other)
    config.symlink_to(other)
    with pytest.raises(SystemExit):
        uninstall.main(["--mode", "full"])
    assert config.is_symlink() and (installation.home / "sessions/current").is_file()


def test_profile_containing_source_is_never_wiped(installation, monkeypatch):
    checkout = installation.home / "mine"
    installation.project.rename(checkout)
    monkeypatch.setattr(uninstall, "get_project_root", lambda: checkout)
    with pytest.raises(SystemExit):
        uninstall.main(["--mode", "full"])
    assert (checkout / "important.txt").read_text() == "local edits"
    assert (installation.home / "sessions/current").exists()
