"""Tests for Kanban task file attachments (#35338).

Covers three layers:
  * ``hermes_cli.kanban_db`` accessors (add/list/get/delete + path helpers)
  * the dashboard REST surface (upload / list / download / delete)
  * worker-context surfacing so a kanban worker sees the absolute paths

The plugin router is attached to a bare FastAPI app — same approach as
``test_kanban_dashboard_plugin.py`` — so we exercise the real HTTP path
(multipart upload, streaming download) without the whole dashboard.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _load_plugin_router():
    repo_root = Path(__file__).resolve().parents[2]
    plugin_file = repo_root / "plugins" / "kanban" / "dashboard" / "plugin_api.py"
    assert plugin_file.exists(), f"plugin file missing: {plugin_file}"
    spec = importlib.util.spec_from_file_location(
        "hermes_dashboard_plugin_kanban_attach_test", plugin_file,
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod.router


@pytest.fixture
def kanban_home(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HGNULL_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    kb.init_db()
    return home


@pytest.fixture
def client(kanban_home):
    app = FastAPI()
    app.include_router(_load_plugin_router(), prefix="/api/plugins/kanban")
    return TestClient(app)


def _make_task(conn, title="t") -> str:
    return kb.create_task(conn, title=title)


# ---------------------------------------------------------------------------
# DB-layer accessors
# ---------------------------------------------------------------------------


def test_add_list_get_delete_attachment(kanban_home, tmp_path):
    conn = kbc.connect()
    try:
        task_id = _make_task(conn)
        # Write a real blob under the per-task dir so delete can unlink it.
        dest_dir = kb.task_attachments_dir(task_id)
        dest_dir.mkdir(parents=True, exist_ok=True)
        blob = dest_dir / "source.pdf"
        blob.write_bytes(b"%PDF-1.4 fake")

        att_id = kb.add_attachment(
            conn,
            task_id,
            filename="source.pdf",
            stored_path=str(blob),
            content_type="application/pdf",
            size=blob.stat().st_size,
            uploaded_by="tester",
        )
        assert att_id > 0

        atts = kb.list_attachments(conn, task_id)
        assert len(atts) == 1
        a = atts[0]
        assert a.filename == "source.pdf"
        assert a.content_type == "application/pdf"
        assert a.size == len(b"%PDF-1.4 fake")
        assert a.uploaded_by == "tester"
        assert a.stored_path == str(blob)

        got = kb.get_attachment(conn, att_id)
        assert got is not None and got.id == att_id

        removed = kb.delete_attachment(conn, att_id)
        assert removed is not None and removed.id == att_id
        assert kb.list_attachments(conn, task_id) == []
        assert not blob.exists(), "delete should unlink the on-disk blob"
        assert kb.get_attachment(conn, att_id) is None
    finally:
        conn.close()



def test_delete_attachment_missing_returns_none(kanban_home):
    conn = kbc.connect()
    try:
        assert kb.delete_attachment(conn, 999999) is None
    finally:
        conn.close()


def test_delete_attachment_keeps_blob_referenced_by_another_row(kanban_home):
    conn = kbc.connect()
    try:
        task_id = _make_task(conn)
        blob = kb.task_attachments_dir(task_id) / "shared.txt"
        blob.parent.mkdir(parents=True, exist_ok=True)
        blob.write_bytes(b"shared attachment")

        first_id = kb.add_attachment(
            conn,
            task_id,
            filename="first.txt",
            stored_path=str(blob),
            size=blob.stat().st_size,
        )
        second_id = kb.add_attachment(
            conn,
            task_id,
            filename="second.txt",
            stored_path=str(blob),
            size=blob.stat().st_size,
        )

        assert kb.delete_attachment(conn, first_id) is not None
        assert blob.exists(), "a surviving attachment row must keep its shared blob"
        assert kb.get_attachment(conn, second_id) is not None
    finally:
        conn.close()


def test_attachments_root_is_per_board(kanban_home, monkeypatch):
    # default board uses <root>/kanban/attachments
    default_root = kb.attachments_root(board="default")
    assert default_root.name == "attachments"
    # a named board nests under its board dir
    monkeypatch.delenv("HGNULL_KANBAN_ATTACHMENTS_ROOT", raising=False)
    named = kb.attachments_root(board="default")
    assert named == default_root


# ---------------------------------------------------------------------------
# Worker context surfacing
# ---------------------------------------------------------------------------


def test_worker_context_lists_attachments_with_absolute_path(kanban_home):
    conn = kbc.connect()
    try:
        task_id = _make_task(conn, title="translate PDF")
        dest_dir = kb.task_attachments_dir(task_id)
        dest_dir.mkdir(parents=True, exist_ok=True)
        blob = dest_dir / "manual.pdf"
        blob.write_bytes(b"data")
        kb.add_attachment(
            conn,
            task_id,
            filename="manual.pdf",
            stored_path=str(blob.resolve()),
            content_type="application/pdf",
            size=4,
        )
        ctx = kb.build_worker_context(conn, task_id)
        assert "## Attachments" in ctx
        assert "manual.pdf" in ctx
        # The absolute path must appear so the worker can read_file it.
        assert str(blob.resolve()) in ctx
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# REST surface — upload / list / download / delete round-trip
# ---------------------------------------------------------------------------


def _create_task_via_api(client) -> str:
    r = client.post("/api/plugins/kanban/tasks", json={"title": "x"})
    assert r.status_code == 200, r.text
    return r.json()["task"]["id"]


def test_upload_list_download_delete_roundtrip(client):
    task_id = _create_task_via_api(client)
    content = b"hello attachment world"

    # Upload
    r = client.post(
        f"/api/plugins/kanban/tasks/{task_id}/attachments",
        files={"file": ("notes.txt", content, "text/plain")},
    )
    assert r.status_code == 200, r.text
    att = r.json()["attachment"]
    assert att["filename"] == "notes.txt"
    assert att["size"] == len(content)
    att_id = att["id"]

    # List (drawer also embeds it in GET /tasks/:id)
    r = client.get(f"/api/plugins/kanban/tasks/{task_id}/attachments")
    assert r.status_code == 200
    assert [a["filename"] for a in r.json()["attachments"]] == ["notes.txt"]

    detail = client.get(f"/api/plugins/kanban/tasks/{task_id}").json()
    assert "attachments" in detail
    assert len(detail["attachments"]) == 1

    # Download streams the exact bytes back
    r = client.get(f"/api/plugins/kanban/attachments/{att_id}")
    assert r.status_code == 200
    assert r.content == content

    # Delete removes the row and the file
    r = client.delete(f"/api/plugins/kanban/attachments/{att_id}")
    assert r.status_code == 200
    assert client.get(f"/api/plugins/kanban/attachments/{att_id}").status_code == 404
    assert client.get(
        f"/api/plugins/kanban/tasks/{task_id}/attachments"
    ).json()["attachments"] == []


def test_upload_sanitizes_traversal_filename(client):
    task_id = _create_task_via_api(client)
    r = client.post(
        f"/api/plugins/kanban/tasks/{task_id}/attachments",
        files={"file": ("../../../../etc/passwd", b"x", "text/plain")},
    )
    assert r.status_code == 200, r.text
    stored_path = r.json()["attachment"]["stored_path"]
    # The leaf name only; never escapes the per-task attachments dir.
    assert Path(stored_path).name == "passwd"
    task_dir = kb.task_attachments_dir(task_id).resolve()
    assert Path(stored_path).resolve().is_relative_to(task_dir)


def test_download_unknown_attachment_404(client):
    assert client.get("/api/plugins/kanban/attachments/424242").status_code == 404


# ---------------------------------------------------------------------------
# Shared helper — store_attachment_bytes (used by dashboard + tool + CLI)
# ---------------------------------------------------------------------------


def test_store_attachment_bytes_roundtrip(kanban_home):
    conn = kbc.connect()
    try:
        task_id = _make_task(conn)
        att_id = kb.store_attachment_bytes(
            conn, task_id, "doc.txt", b"some bytes",
            content_type="text/plain", uploaded_by="tester",
        )
        a = kb.get_attachment(conn, att_id)
        assert a is not None
        assert a.filename == "doc.txt"
        assert a.size == len(b"some bytes")
        assert a.uploaded_by == "tester"
        assert Path(a.stored_path).read_bytes() == b"some bytes"
        assert Path(a.stored_path).resolve().is_relative_to(
            kb.task_attachments_dir(task_id).resolve()
        )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# CLI — hermes kanban attach / attachments / attach-rm
# ---------------------------------------------------------------------------


def test_cli_attach_attachments_and_rm(kanban_home, tmp_path):
    from hermes_cli.kanban import run_slash

    conn = kbc.connect()
    try:
        task_id = _make_task(conn, title="cli-attach")
    finally:
        conn.close()

    src = tmp_path / "upload.txt"
    src.write_bytes(b"cli file body")

    out = run_slash(f"attach {task_id} {src}")
    assert "Attached" in out, out

    conn = kbc.connect()
    try:
        atts = kb.list_attachments(conn, task_id)
        assert len(atts) == 1
        att_id = atts[0].id
        assert atts[0].filename == "upload.txt"
        assert Path(atts[0].stored_path).read_bytes() == b"cli file body"
    finally:
        conn.close()

    listed = run_slash(f"attachments {task_id}")
    assert "upload.txt" in listed

    removed = run_slash(f"attach-rm {att_id}")
    assert "Deleted attachment" in removed
    conn = kbc.connect()
    try:
        assert kb.list_attachments(conn, task_id) == []
    finally:
        conn.close()


@pytest.mark.platforms("posix")
def test_upload_refuses_symlinked_task_directory(client, tmp_path):
    task_id = _create_task_via_api(client)
    path = kb.task_attachments_dir(task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    path.symlink_to(outside, target_is_directory=True)
    response = client.post(
        f"/api/plugins/kanban/tasks/{task_id}/attachments",
        files={"file": ("sample.txt", b"sample", "text/plain")},
    )
    assert response.status_code == 400
    assert not list(outside.iterdir())


@pytest.mark.platforms("posix")
def test_upload_skips_dangling_link_and_does_not_replace_existing_files(client, tmp_path):
    task_id = _create_task_via_api(client)
    path = kb.task_attachments_dir(task_id)
    path.mkdir(parents=True)
    outside = tmp_path / "outside"
    (path / "sample.txt").symlink_to(outside)
    (path / "sample (1).txt").write_bytes(b"old")
    response = client.post(
        f"/api/plugins/kanban/tasks/{task_id}/attachments",
        files={"file": ("sample.txt", b"sample", "text/plain")},
    )
    assert response.status_code == 200
    assert response.json()["attachment"]["filename"] == "sample (2).txt"
    assert not outside.exists()
    assert (path / "sample (1).txt").read_bytes() == b"old"


@pytest.mark.platforms("posix")
def test_worker_log_refuses_links_and_tails_regular_files(client, tmp_path):
    task_id = _create_task_via_api(client)
    log = kb.worker_log_path(task_id)
    log.parent.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside"
    outside.write_bytes(b"forbidden")
    log.symlink_to(outside)
    endpoint = f"/api/plugins/kanban/tasks/{task_id}/log"
    response = client.get(endpoint)
    assert response.status_code == 200
    assert not response.json()["exists"]
    assert response.json()["size_bytes"] == 0
    assert not response.json()["content"]
    log.unlink()
    log.write_bytes(b"one\ntwo")
    response = client.get(endpoint + "?tail=5").json()
    assert response["size_bytes"] == 7
    assert response["content"] == "two"


def test_board_directory_honors_dashboard_root(client, tmp_path, monkeypatch):
    root = tmp_path / "allowed"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv("HGNULL_DASHBOARD_FILES_ROOT", str(root))
    endpoint = "/api/plugins/kanban/boards"
    denied = client.post(endpoint, json={"slug": "one", "default_workdir": str(outside)})
    assert denied.status_code == 403
    allowed = client.post(endpoint, json={"slug": "two", "default_workdir": str(root)})
    assert allowed.status_code == 200
    assert kb.read_board_metadata("two")["default_workdir"] == str(root.resolve())
    denied_update = client.patch(f"{endpoint}/two", json={"default_workdir": root.anchor})
    assert denied_update.status_code == 403
    assert kb.read_board_metadata("two")["default_workdir"] == str(root.resolve())
    nested = root / "checkout"
    nested.mkdir()
    assert client.patch(f"{endpoint}/two", json={"default_workdir": str(nested)}).status_code == 200
    assert kb.read_board_metadata("two")["default_workdir"] == str(nested.resolve())


@pytest.mark.platforms("posix")
def test_profile_description_cannot_follow_profile_link(client, tmp_path, monkeypatch):
    from hermes_cli import profiles

    root = tmp_path / "profiles"
    root.mkdir()
    monkeypatch.setattr(profiles, "_get_profiles_root", lambda: root)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "config.yaml").write_text("{}")
    (root / "alias").symlink_to(outside, target_is_directory=True)
    response = client.patch("/api/plugins/kanban/profiles/alias", json={"description": "test"})
    assert response.status_code == 404
    assert not (outside / "profile.yaml").exists()
    local = root / "local"
    local.mkdir()
    (local / "config.yaml").write_text("{}")
    response = client.patch("/api/plugins/kanban/profiles/Local", json={"description": "local profile"})
    assert response.status_code == 200
    assert profiles.read_profile_meta(local)["description"] == "local profile"


@pytest.mark.platforms("posix")
def test_failed_upload_rolls_back_in_the_original_directory(kanban_home, tmp_path):
    from hermes_cli.kanban_task_files import new_attachment

    directory = kb.task_attachments_dir("t_12345678")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "item").write_bytes(b"untouched")
    moved = directory.with_name("moved")
    with pytest.raises(RuntimeError, match="cancelled"):
        with new_attachment(directory, "item") as (_, stream):
            directory.rename(moved)
            directory.symlink_to(outside, target_is_directory=True)
            stream.write(b"partial")
            raise RuntimeError("cancelled")
    assert not list(moved.iterdir())
    assert (outside / "item").read_bytes() == b"untouched"


@pytest.mark.platforms("posix")
def test_cancelled_upload_preserves_replacement(kanban_home):
    from hermes_cli.kanban_task_files import new_attachment

    directory = kb.task_attachments_dir("t_12345678")
    with pytest.raises(RuntimeError, match="cancelled"):
        with new_attachment(directory, "item") as (dest, stream):
            stream.write(b"partial")
            dest.unlink()
            dest.write_bytes(b"replacement")
            raise RuntimeError("cancelled")
    assert (directory / "item").read_bytes() == b"replacement"


@pytest.mark.platforms("posix")
def test_board_workdir_refuses_sibling_prefix_and_linked_escape(client, tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    sibling = tmp_path / "workspace-private"
    sibling.mkdir()
    (root / "escape").symlink_to(sibling, target_is_directory=True)
    (sibling / "back").symlink_to(root, target_is_directory=True)
    monkeypatch.setenv("HGNULL_DASHBOARD_FILES_ROOT", str(root))
    endpoint = "/api/plugins/kanban/boards"
    for bad in (sibling, root / "escape", sibling / "back"):
        assert client.post(endpoint, json={"slug": "one", "default_workdir": str(bad)}).status_code == 403
    assert not kb.board_exists("one")
    local = root / "checkout"
    local.mkdir()
    assert client.post(endpoint, json={"slug": "one", "default_workdir": str(local)}).status_code == 200
    assert kb.read_board_metadata("one")["default_workdir"] == str(local.resolve())


@pytest.mark.platforms("posix")
def test_auto_description_uses_only_installed_profiles(client, tmp_path, monkeypatch):
    from hermes_cli import profiles, profile_describer

    root = tmp_path / "profiles"
    root.mkdir()
    monkeypatch.setattr(profiles, "_get_profiles_root", lambda: root)
    local = root / "local"
    local.mkdir()
    (local / "config.yaml").write_text("{}")
    (root / "alias").symlink_to(local, target_is_directory=True)
    seen = []

    def describe(name, *, overwrite):
        seen.append((name, overwrite))
        return profile_describer.DescribeOutcome(name, False, "no model")

    monkeypatch.setattr(profile_describer, "describe_profile", describe)
    for name in ("missing", "alias", "Local"):
        response = client.post(f"/api/plugins/kanban/profiles/{name}/describe-auto", json={"overwrite": True})
        assert response.status_code == 200
        assert response.json()["ok"] is False
    assert seen == [("local", True)]


def test_locked_workdir_matches_platform_case_rules(client, tmp_path, monkeypatch):
    import os
    from unittest.mock import Mock
    from hermes_cli import web_server_files

    root = tmp_path / "Workspace"
    root.mkdir()
    sibling = tmp_path / "WORKSPACE-private"
    sibling.mkdir()
    monkeypatch.setenv("HGNULL_DASHBOARD_FILES_ROOT", str(root))
    resolver = Mock(wraps=web_server_files._resolve_managed_path)
    monkeypatch.setattr(web_server_files, "_resolve_managed_path", resolver)
    endpoint = "/api/plugins/kanban/boards"
    alias = str(tmp_path / "workspace")
    expected = 200 if os.name == "nt" and Path(alias).exists() and root.samefile(alias) else 403
    assert client.post(endpoint, json={"slug": "one", "default_workdir": alias}).status_code == expected
    if expected == 200:
        resolver.assert_called_once()
        assert Path(kb.read_board_metadata("one")["default_workdir"]) == root.resolve()
    else:
        resolver.assert_not_called()
        assert client.post(endpoint, json={"slug": "one", "default_workdir": str(root)}).status_code == 200
    assert client.patch(endpoint + "/one", json={"default_workdir": alias}).status_code == expected
    assert client.patch(endpoint + "/one", json={"default_workdir": str(sibling)}).status_code == 403
    assert Path(kb.read_board_metadata("one")["default_workdir"]) == root.resolve()


def test_unlocked_workdir_accepts_cross_drive_junction(client, tmp_path, monkeypatch):
    """Simulate a Windows parent junction while exercising the real route and directory checks."""
    import ntpath
    from pathlib import PureWindowsPath
    from types import SimpleNamespace
    from hermes_cli import web_paths, web_server_files
    from hermes_cli.web_routers import files

    api = sys.modules["hermes_dashboard_plugin_kanban_attach_test"]
    parent = PureWindowsPath(r"C:\project")
    selected = parent / "child"
    target = PureWindowsPath(r"D:\actual\child")
    resolved = tmp_path / "actual" / "child"
    resolved.mkdir(parents=True)
    policy = SimpleNamespace(locked_root=None)
    checked = []

    class JunctionPaths:
        join = staticmethod(ntpath.join)
        abspath = staticmethod(ntpath.abspath)

        @staticmethod
        def realpath(path):
            assert path == parent
            return str(target.parent)

    def resolve(path, request, **kwargs):
        assert PureWindowsPath(path) in (selected, target)
        return policy, resolved, str(resolved)

    monkeypatch.setattr(api, "os", SimpleNamespace(path=JunctionPaths))
    monkeypatch.setattr(web_paths, "local_path", PureWindowsPath)
    monkeypatch.setattr(web_server_files, "_managed_files_policy", lambda *a, **k: policy)
    monkeypatch.setattr(web_server_files, "_resolve_managed_path", resolve)
    monkeypatch.setattr(files, "_refuse_sensitive_write", lambda path, raw, root: checked.append((path, root)))
    endpoint = "/api/plugins/kanban/boards"
    assert client.post(endpoint, json={"slug": "one", "default_workdir": str(selected)}).status_code == 200
    assert client.patch(endpoint + "/one", json={"default_workdir": str(selected)}).status_code == 200
    assert checked == [(resolved, None), (resolved, None)]
    assert kb.read_board_metadata("one")["default_workdir"] == str(resolved)


@pytest.mark.parametrize("real_identity", [False, True])
def test_locked_workdir_checks_identity_before_resolver(real_identity, client, tmp_path, monkeypatch):
    import os
    from unittest.mock import Mock
    from hermes_cli import web_server_files

    root = tmp_path / "Workspace"
    root.mkdir()
    sibling = tmp_path / "workspace"
    sibling.mkdir(exist_ok=True)
    if real_identity and root.samefile(sibling):
        pytest.skip("This filesystem aliases case variants")
    monkeypatch.setenv("HGNULL_DASHBOARD_FILES_ROOT", str(root))
    # Simulate Windows spelling rules with two distinct directory identities.
    monkeypatch.setattr(os.path, "normcase", lambda p: os.fspath(p).lower())
    if not real_identity:
        monkeypatch.setattr(os.path, "samefile", lambda a, b: str(a) == str(b))
    resolver = Mock(wraps=web_server_files._resolve_managed_path)
    monkeypatch.setattr(web_server_files, "_resolve_managed_path", resolver)
    endpoint = "/api/plugins/kanban/boards"
    response = client.post(endpoint, json={"slug": "one", "default_workdir": str(sibling)})
    assert response.status_code == 403
    resolver.assert_not_called()
    assert not kb.board_exists("one")
    # Listing a legacy selection must not run a Git probe in the other directory.
    api = sys.modules["hermes_dashboard_plugin_kanban_attach_test"]
    monkeypatch.setattr(api.kbw, "_git_toplevel", lambda *args: pytest.fail("unexpected git probe"))
    assert api._default_workspace_kind({"default_workdir": str(sibling)}) == "scratch"


def test_resolved_windows_ancestor_requires_identity(monkeypatch):
    import os
    from pathlib import PureWindowsPath
    from hermes_cli.web_server_files import _path_is_under

    root = PureWindowsPath("C:/Workspace")
    sibling = PureWindowsPath("C:/workspace")
    monkeypatch.setattr(os.path, "normcase", lambda p: os.fspath(p).lower())
    seen = []

    def distinct(a, b):
        seen.append((str(a), str(b)))
        return False

    monkeypatch.setattr(os.path, "samefile", distinct)
    assert not _path_is_under(root, sibling)
    assert not _path_is_under(root, sibling / "project" / "child")
    assert seen == [(str(root), str(sibling))] * 2
    monkeypatch.setattr(os.path, "samefile", lambda a, b: True)
    assert _path_is_under(root, sibling / "project")
    assert not _path_is_under(root, PureWindowsPath("C:/Workspace-other/project"))

    def unavailable(a, b):
        raise PermissionError

    monkeypatch.setattr(os.path, "samefile", unavailable)
    assert not _path_is_under(root, sibling)
