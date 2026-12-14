"""An application name in a directory, label, or filename never establishes ownership."""
import subprocess

import pytest

from hermes_cli import uninstall
from tests.hermes_cli.uninstall_test_support import installation


@pytest.mark.parametrize("mode", ["lite", "full", "gui", "data"])
def test_host_artifacts_and_upstream_profile_survive(installation, monkeypatch, mode):
    paths = [
        ".hermes/config.yaml", ".hermes/sessions/existing", ".cache/hermes/index",
        ".local/share/hermes/data", ".config/systemd/user/hermes-gateway.service",
        ".local/share/applications/hermes.desktop", ".local/share/applications/hgnull.desktop",
        "Library/LaunchAgents/ai.hermes.gateway.plist", "Library/LaunchAgents/ai.hermes.gateway-work.plist",
        "Library/LaunchAgents/io.nousresearch.hermes-agent.gateway.plist",
        "Library/Application Support/hgnull/prefs", "Library/Caches/other.hermes/data",
        "Library/Caches/com.nousresearch.hermes/cache", "Library/Logs/Hermes/log",
        "Library/WebKit/hermes/db", "Library/HTTPStorages/hermes/data",
        "Library/Saved Application State/hermes.savedState/state",
        "Library/Caches/hgnull/other", "Library/Caches/hermes-setup/index",
        "Library/Caches/com.nousresearch.hermes.setup/data",
    ]
    for name in paths:
        path = installation.user / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("model: {}")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("unexpected service command"))
    assert uninstall.main(["--mode", mode]) == 0
    for name in paths:
        assert (installation.user / name).read_text() == "model: {}"
    assert (installation.project / "important.txt").read_text() == "local edits"
    assert installation.home.exists() is (mode != "full")
