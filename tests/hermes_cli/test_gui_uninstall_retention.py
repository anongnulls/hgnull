"""Desktop removal preserves the shared workspace and preview never mutates files."""
from types import SimpleNamespace

import pytest

from hermes_cli import uninstall
from tests.hermes_cli.uninstall_test_support import installation, make_app


@pytest.mark.parametrize("mode", ["local", "record-only", "opt-in", "unselected"])
@pytest.mark.parametrize("dry_run", [True, False])
def test_gui_removal_keeps_agent_data_and_shared_workspace_dependencies(installation, monkeypatch, mode, dry_run):
    home, user, project = installation.home, installation.user, installation.project
    protected = [project / "node_modules/shared/index.js", project / "hermes_cli/web_dist/index.html",
                 project / ".venv/bin/python", home / "sessions/current", home / ".env"]
    for path in protected:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"keep")
    record = home / "desktop-installed-apps.json"
    record.write_text("{}")
    targets = [record]
    if mode != "record-only":
        targets.append(make_app(project / "dist", project))
        frame = home / "desktop-window"
        frame.write_text("frame")
        targets.append(frame)
    if mode in {"opt-in", "unselected"}:
        copy = make_app(user / "Applications", project)
        if mode == "opt-in":
            targets.append(copy)
            monkeypatch.setenv("HGNULL_APP_INSTALL_DIR", str(copy.parent))
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("unexpected confirmation"))
    args = SimpleNamespace(yes=not dry_run, dry_run=dry_run)
    if dry_run:
        uninstall.run_uninstall(args)
    uninstall.run_gui_uninstall(args)
    assert all(path.read_bytes() == b"keep" for path in protected)
    assert all(path.exists() is dry_run for path in targets)
    if mode == "unselected":
        assert (copy / "Contents/MacOS/hgnull-app").exists()
