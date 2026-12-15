"""Disposable installer outputs. Never point a destructive test at the running checkout."""
from pathlib import Path
import plistlib
import shlex
from types import SimpleNamespace

import pytest

from hermes_cli import uninstall


@pytest.fixture
def installation(tmp_path, monkeypatch):
    user = tmp_path / "home"
    home = user / ".hgnull"
    project = tmp_path / "source checkout"
    (project / ".git").mkdir(parents=True)
    (project / "hermes_cli").mkdir()
    (project / ".venv/bin").mkdir(parents=True)
    (project / "important.txt").write_text("local edits")
    (home / "sessions").mkdir(parents=True)
    (home / "config.yaml").write_text("model: {}\n")
    (home / "sessions/current").write_text("current")
    monkeypatch.setattr(Path, "home", lambda: user)
    monkeypatch.setenv("HOME", str(user))
    monkeypatch.setenv("HGNULL_HOME", str(home))
    monkeypatch.setenv("HERMES_HOME", str(user / ".hermes"))
    monkeypatch.delenv("HGNULL_APP_INSTALL_DIR", raising=False)
    monkeypatch.delenv("HGNULL_BIN_DIR", raising=False)
    monkeypatch.setattr(uninstall, "get_project_root", lambda: project)
    return SimpleNamespace(user=user, home=home, project=project)


def make_app(parent, project):
    app = parent / "hgnull.app"
    contents = app / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Helpers").mkdir()
    (contents / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleIdentifier": "dev.hgnull.app",
        "CFBundleExecutable": "hgnull-app",
    }))
    (contents / "MacOS/hgnull-app").write_bytes(b"fixture")
    python = shlex.quote(str(project / ".venv/bin/python"))
    (contents / "Helpers/hgnull").write_text(
        f'#!/bin/sh\nexec {python} -I -m hermes_cli.main "$@" --ready-fd 3 3>&1 1>/dev/null\n'
    )
    return app
