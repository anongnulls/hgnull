"""Only a confirmed data wipe may drain a gateway identified by this profile."""
from types import SimpleNamespace

import pytest

from hermes_cli import uninstall
from tests.hermes_cli.uninstall_test_support import installation


@pytest.mark.parametrize("supervisor", ["systemd", "launchd", "desktop", "external"])
@pytest.mark.parametrize("mode", ["data", "full"])
def test_supervised_gateway_blocks_removal(installation, monkeypatch, supervisor, mode):
    called = []

    def identify(home):
        called.append(home)
        return {"pid": 42, "hermes_home": str(home), "supervisor": supervisor}

    monkeypatch.setattr("gateway.control_socket.identify_gateway", identify)
    with pytest.raises(SystemExit) as exc:
        uninstall.main(["--mode", mode])
    assert exc.value.code == 1
    assert called == [installation.home]
    assert (installation.home / "sessions/current").is_file()
    assert (installation.project / "important.txt").is_file()


def test_no_gateway_access_without_data_confirmation(installation, monkeypatch):
    monkeypatch.setattr("gateway.control_socket.identify_gateway", lambda *a, **k: pytest.fail("gateway contacted"))
    uninstall.main(["--mode", "lite"])
    uninstall.run_uninstall(SimpleNamespace(full=True, yes=True, dry_run=True))
    monkeypatch.setattr("builtins.input", lambda *args: "invalid")
    uninstall.run_uninstall(SimpleNamespace(full=True, yes=False, dry_run=False))
    assert (installation.home / "sessions/current").is_file()
