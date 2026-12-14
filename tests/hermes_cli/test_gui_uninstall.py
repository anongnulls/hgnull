"""Discovery must distinguish the local app, a verified copy, and unrelated bundles."""
import sys

import pytest

import hermes_cli.gui_uninstall as gu
from tests.hermes_cli.uninstall_test_support import installation, make_app


def test_gui_install_summary_shape(installation, monkeypatch):
    project, home = installation.project, installation.home
    local = make_app(project / "dist", project)
    copy = make_app(installation.user / "Apps", project)
    assert gu.gui_install_summary(home)["packaged_app_paths"] == []
    monkeypatch.setenv("HGNULL_APP_INSTALL_DIR", str(copy.parent))
    summary = gu.gui_install_summary(home)
    assert summary["agent_installed"] is True
    assert summary["gui_installed"] is True
    assert summary["source_built_artifacts"] == [str(local)]
    assert summary["packaged_app_paths"] == [str(copy)]
    assert summary["hermes_home"] == str(home)
    assert summary["platform"] == sys.platform


@pytest.mark.parametrize("reason", ["wrong-interpreter", "broken-plist", "wrong-id", "linked-app", "linked-contents"])
def test_unowned_desktop_artifact_is_never_removed(installation, monkeypatch, reason):
    project = installation.project
    destination = installation.user / "Apps"
    bundle = make_app(destination, project if reason != "wrong-interpreter" else installation.user / "other")
    if reason == "broken-plist":
        (bundle / "Contents/Info.plist").write_bytes(b"not a plist")
    elif reason == "wrong-id":
        info = bundle / "Contents/Info.plist"
        info.write_bytes(info.read_bytes().replace(b"dev.hgnull.app", b"com.example.another"))
    elif reason in ("linked-app", "linked-contents"):
        link = bundle if reason == "linked-app" else bundle / "Contents"
        real = installation.user / "unrelated"
        link.rename(real)
        link.symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("HGNULL_APP_INSTALL_DIR", str(destination))
    assert gu.uninstall_gui(installation.home) == []
    assert (bundle / "Contents/MacOS/hgnull-app").is_file()


def test_preserve_desktop_entries_and_icons(installation, monkeypatch):
    xdg = installation.user / "xdg"
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg))
    for path in (xdg / "applications/hgnull.desktop", xdg / "applications/hermes.desktop",
                 xdg / "icons/hicolor/512x512/apps/hermes.png"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("external")
    assert gu.uninstall_gui(installation.home) == []
    assert sum(1 for path in xdg.rglob("*") if path.is_file()) == 3


@pytest.mark.platforms("posix")  # POSIX symlink semantics
def test_remove_path_handles_symlink(tmp_path):
    target = tmp_path / "real"
    target.mkdir()
    link = tmp_path / "link"
    link.symlink_to(target)
    assert gu._remove_path(link) is True
    assert not link.exists()
    # The symlink is gone but its target is untouched.
    assert target.exists()


def test_uninstall_args_namespace_mode_mapping():
    """_UninstallArgs maps mode → the gui/full flags run_uninstall reads."""
    from hermes_cli import uninstall

    gui = uninstall._UninstallArgs(mode="gui")
    assert gui.gui is True and gui.full is False and gui.yes is True

    lite = uninstall._UninstallArgs(mode="lite")
    assert lite.gui is False and lite.full is False and lite.yes is True

    full = uninstall._UninstallArgs(mode="full")
    assert full.gui is False and full.full is True and full.yes is True

