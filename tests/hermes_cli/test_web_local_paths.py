"""Filesystem boundaries shared by authenticated dashboard requests."""

from pathlib import Path

import pytest
from fastapi import HTTPException

from hermes_cli.web_paths import asset_path, local_path


def test_local_path_keeps_valid_spellings(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert local_path("~/notes/文.md") == tmp_path / "notes/文.md"
    assert local_path("a/./b") == Path("a/b")
    assert local_path(str(tmp_path)) == tmp_path
    assert local_path("") == Path(".")


@pytest.mark.parametrize("name", ["~other/item", "a/../b", "//host/path", "a\x00b", "a\rb"])
def test_local_path_refuses_ambiguous_names(name):
    with pytest.raises(HTTPException):
        local_path(name)


@pytest.mark.parametrize("escape", [
    "../project-new/notes",
    pytest.param("../project/alias/notes", marks=pytest.mark.require_symlinks),
])
def test_parent_reference_checked_against_real_session_directory(tmp_path, escape):
    project = tmp_path / "project"
    project.mkdir()
    sibling = tmp_path / "project-new"
    sibling.mkdir()
    if "alias" in escape:
        (project / "alias").symlink_to(sibling, target_is_directory=True)
    assert local_path("../project/notes", session_base=str(project)) == project.resolve() / "notes"
    with pytest.raises(HTTPException):
        local_path(escape, session_base=str(project))


@pytest.mark.require_symlinks
def test_asset_path_refuses_symlink_into_sibling(tmp_path):
    root, sibling = tmp_path / "public", tmp_path / "public-dev"
    root.mkdir()
    sibling.mkdir()
    (root / "alias").symlink_to(sibling, target_is_directory=True)
    assert asset_path(root, "assets/theme.css") == root.resolve() / "assets/theme.css"
    with pytest.raises(HTTPException):
        asset_path(root, "alias/theme.css")


@pytest.mark.parametrize("escape", [
    "project-new", pytest.param("project/alias", marks=pytest.mark.require_symlinks),
])
def test_git_path_follows_locked_root(tmp_path, monkeypatch, escape):
    from hermes_cli.web_routers.git import _git_path

    root, sibling = tmp_path / "project", tmp_path / "project-new"
    root.mkdir()
    sibling.mkdir()
    if escape == "project/alias":
        (root / "alias").symlink_to(sibling, target_is_directory=True)
    monkeypatch.setenv("HGNULL_DASHBOARD_FILES_ROOT", str(root))
    assert _git_path(str(root)) == str(root.resolve())
    with pytest.raises(HTTPException) as exc:
        _git_path(str(tmp_path / escape))
    assert exc.value.status_code == 403


def test_git_discovery_stops_at_locked_root(tmp_path):
    from hermes_cli.web_routers.files import _fs_find_git_root

    (tmp_path / ".git").mkdir()
    root = tmp_path / "workspace"
    child = root / "pkg"
    child.mkdir(parents=True)
    assert _fs_find_git_root(child, root) is None
    (root / ".git").mkdir()
    assert _fs_find_git_root(child, root) == str(root)


def test_windows_drive_must_be_registered(monkeypatch):
    from hermes_cli import web_paths

    monkeypatch.setattr(web_paths.os, "listdrives", lambda: ["C:\\", "Q:\\"], raising=False)
    assert web_paths._drive_root("q:") == Path("Q:\\")
    for drive in ("D:", "1:", "C", "Ç:", r"\\server\share", r"\\?\C:"):
        with pytest.raises(HTTPException):
            web_paths._drive_root(drive)
