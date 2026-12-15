"""Keep-data retains the active profile's window state. External app state is never swept."""
import pytest

from hermes_cli import uninstall
from tests.hermes_cli.uninstall_test_support import installation


@pytest.mark.parametrize("mode", ["gui", "full", "lite", "data"])
def test_user_data_scope(installation, mode):
    window = installation.home / "desktop-window"
    window.write_text("window position")
    other = installation.user / "Library/Application Support/hgnull/preferences"
    other.parent.mkdir(parents=True)
    other.write_text("external")
    assert uninstall.main(["--mode", mode]) == 0
    assert window.exists() is (mode == "lite")
    assert (installation.home / "sessions/current").exists() is (mode in {"gui", "lite"})
    assert other.read_text() == "external"
