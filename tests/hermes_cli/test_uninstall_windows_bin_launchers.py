"""No implicit Windows launcher or registry sweep during uninstall."""
import sys
from types import SimpleNamespace

import pytest

from hermes_cli import uninstall
from tests.hermes_cli.uninstall_test_support import installation


@pytest.mark.parametrize("named", [True, False])
@pytest.mark.parametrize("mode", ["lite", "gui", "data", "full"])
def test_preserve_other_launchers_and_user_environment(installation, monkeypatch, named, mode):
    home = installation.home
    if named:
        profile = home / "profiles" / "work"
        profile.mkdir(parents=True)
        (profile / "config.yaml").write_text("model: {}")
        monkeypatch.setenv("HGNULL_HOME", str(profile))
    bin_dir = home / "bin"
    bin_dir.mkdir()
    files = ("hermes.exe", "hermes-acp.cmd", "user-script.exe")
    for name in files:
        (bin_dir / name).write_bytes(b"launcher")
    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(
        OpenKey=lambda *a, **k: pytest.fail("unexpected registry access"),
    ))
    uninstall.main(["--mode", mode])
    if not named and mode == "full":
        assert not home.exists()
    else:
        assert all((bin_dir / name).read_bytes() == b"launcher" for name in files)
