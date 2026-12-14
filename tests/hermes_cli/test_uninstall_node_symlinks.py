"""Only the two installer links in the chosen directory may be unlinked."""
import pytest

from hermes_cli import uninstall
from tests.hermes_cli.uninstall_test_support import installation


@pytest.mark.parametrize("opt_in", [False, True])
@pytest.mark.parametrize("directory", [".local/bin", "usr/local/bin", "other folder"])
def test_installer_links_and_node_binaries(installation, monkeypatch, directory, opt_in):
    output = installation.user / directory
    output.mkdir(parents=True)
    if opt_in:
        monkeypatch.setenv("HGNULL_BIN_DIR", str(output))
    for name in ("hgnull", "hgnull-acp"):
        (output / name).symlink_to(installation.project / ".venv/bin" / name)
    retained = {}
    for name in ("node", "npx", "npm", "hermes", "hermes-agent", "hermes-acp"):
        target = installation.user / (".nvm" if name == "npm" else ".hermes") / "bin" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"kept")
        (output / name).symlink_to(target)
        retained[output / name] = target
    uninstall.main(["--mode", "lite"])
    for name in ("hgnull", "hgnull-acp"):
        assert (output / name).is_symlink() is not opt_in
    for link, target in retained.items():
        assert link.readlink() == target and target.read_bytes() == b"kept"


@pytest.mark.parametrize("kind", ["regular", "other-checkout", "indirect", "linked-directory"])
def test_unowned_command_is_preserved(installation, monkeypatch, kind):
    output = installation.user / "bin"
    output.mkdir()
    link = output / "hgnull"
    selected = output
    if kind == "regular":
        link.write_text("from hermes_cli import main")
    elif kind == "other-checkout":
        link.symlink_to(installation.user / "other/.venv/bin/hgnull")
    elif kind == "indirect":
        indirect = installation.user / "indirect"
        indirect.symlink_to(installation.project / ".venv/bin/hgnull")
        link.symlink_to(indirect)
    else:
        selected = installation.user / "linked"
        selected.symlink_to(output, target_is_directory=True)
        link.symlink_to(installation.project / ".venv/bin/hgnull")
    monkeypatch.setenv("HGNULL_BIN_DIR", str(selected))
    uninstall.main(["--mode", "lite"])
    assert link.is_symlink() or link.read_text() == "from hermes_cli import main"
