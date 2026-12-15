"""Uninstall must leave the shell environment byte-for-byte unchanged."""
import stat
from pathlib import Path

import pytest

from hermes_cli import uninstall
from tests.hermes_cli.uninstall_test_support import installation


@pytest.mark.parametrize("name", [".bashrc", ".bash_profile", ".profile", ".zshrc", ".zprofile", ".config/fish/config.fish"])
@pytest.mark.parametrize("linked", [True, False])
def test_shell_config_is_never_opened(installation, monkeypatch, name, linked):
    path = installation.user / name
    path.parent.mkdir(parents=True, exist_ok=True)
    target = installation.user / "shared-rc" if linked else path
    content = b'# hgnull\nexport PATH="$HOME/.hermes/bin:$PATH"\nexport EDITOR=vim\n'
    target.write_bytes(content)
    target.chmod(0o644)
    if linked:
        path.symlink_to(target)
    original_mode = stat.S_IMODE(path.stat().st_mode)
    original_open = Path.open

    def protected_open(self, *args, **kwargs):
        if self in (target, path):
            pytest.fail(f"unexpected shell access: {self}")
        return original_open(self, *args, **kwargs)

    with monkeypatch.context() as changes:
        changes.setattr(Path, "open", protected_open)
        assert uninstall.main(["--mode", "lite"]) == 0
    assert path.is_symlink() == linked
    assert path.read_bytes() == content
    assert stat.S_IMODE(path.stat().st_mode) == original_mode
    assert not list(installation.user.glob("*.tmp"))
