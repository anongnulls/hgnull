"""Local file-ticket checks with synthetic files and no network shares."""

import contextlib
import ntpath
import os
from pathlib import PureWindowsPath
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from hermes_cli import sqlite_safe_read, web_paths, web_server_files
from hermes_cli.web_routers import files
from hermes_cli.web_server_file_tickets import FileAuthority


@pytest.mark.asyncio
async def test_loopback_decode_fallback_only_for_media(monkeypatch):
    from terminal_backends import local

    probes = []

    class MediaPath(PureWindowsPath):
        def resolve(self, strict=False):
            probes.append(("resolve", self))
            return self

        def exists(self):
            probes.append(("exists", self))
            return self.name == "video clip.mp4"

    for module in (web_paths, web_server_files):
        monkeypatch.setattr(module, "os", SimpleNamespace(name="nt", path=ntpath, sep="\\"))
        monkeypatch.setattr(module, "Path", MediaPath)
    monkeypatch.setattr(local, "_msys_to_windows_path", lambda name: name)
    share = "//127.0.0.1/media/"
    policy = web_server_files.ManagedFilesPolicy(MediaPath(share), None, True)
    monkeypatch.setattr(web_server_files, "_managed_files_policy", lambda *a, **k: policy)
    raw = share + "video%20clip.mp4"
    monkeypatch.setattr(web_server_files, "_agent_container_path", lambda *a, **k: None)
    monkeypatch.setattr(web_server_files, "_is_unmapped_container_path", lambda *a, **k: False)
    monkeypatch.setattr(files, "_fs_profile_home", lambda profile: None)
    monkeypatch.setattr(files, "_agent_path_scope", lambda _: contextlib.nullcontext())
    monkeypatch.setattr(files, "_session_workspace", lambda *a: ("", ""))
    session_path = await files._fs_download_path(raw, None, "example", session={}, media_only=True)
    assert session_path == MediaPath(share + "video clip.mp4")
    assert ("exists", MediaPath(raw)) in probes
    assert ("exists", session_path) in probes
    assert web_server_files._fs_path(raw, media_only=True, decode_fallback=False) == MediaPath(raw)
    probes.clear()
    root = MediaPath(share + "clips")
    policy = web_server_files.ManagedFilesPolicy(root, root, False)
    for path in (raw, str(root / "video%20clip.mp4")):
        with pytest.raises(HTTPException) as exc:
            await files._fs_download_path(path, None, "example", session={}, media_only=True)
        assert exc.value.status_code == 403
        assert not probes
    for value in (share + "%2e%2e/video%20clip.mp4", share + "a%5c..%5cvideo%20clip.mp4"):
        assert web_server_files._decoded_candidate(value, media_only=True) is None
    with pytest.raises(HTTPException) as exc:
        web_server_files._fs_path(raw)
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc:
        web_server_files._fs_path("//other.invalid/media/video%20clip.mp4", media_only=True)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["stream", "download"])
@pytest.mark.parametrize("swap", ["file", "parent"])
async def test_ticket_rejects_replacement_during_database_guard(tmp_path, monkeypatch, route, swap):
    root = tmp_path.resolve() / "managed"
    root.mkdir()
    target = root / "example.mp4"
    target.write_bytes(b"first")
    outside = tmp_path / "outside"
    outside.mkdir()
    replacement = outside / target.name
    replacement.write_bytes(b"other")
    authority = FileAuthority(target, ())
    policy = web_server_files.ManagedFilesPolicy(root, root, False)
    monkeypatch.setattr(web_server_files, "_managed_files_policy", lambda *a, **k: policy)
    monkeypatch.setattr(files, "_fs_profile_home", lambda profile: root)
    monkeypatch.setattr(files, "_is_local_sensitive_path", lambda path: False)

    @contextlib.contextmanager
    def swap_before_open(path, *, what):
        assert path == target and what == "serve"
        if swap == "file":
            os.replace(replacement, target)
        else:
            root.rename(tmp_path / "old")
            try:
                root.symlink_to(outside, target_is_directory=True)
            except OSError:
                pytest.skip("directory symlinks unavailable")
        yield

    monkeypatch.setattr(files, "offline_file_access", swap_before_open)
    request = SimpleNamespace(state=SimpleNamespace(file_ticket_authority=authority))
    if route == "stream":
        response = await files._managed_file_response(
            request, str(target), content_disposition_type="inline", media_only=True)
    else:
        response = await files._ticketed_fs_download(request, authority, None)
    with pytest.raises(HTTPException) as exc:
        with response._opener():
            pytest.fail("the ticket accepted a replacement")
    assert exc.value.status_code == 403


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm"])
def test_ticket_rejects_tracked_database_and_sidecars(tmp_path, suffix):
    main = tmp_path.resolve() / "sample.db"
    target = main.with_name(main.name + suffix)
    target.write_bytes(b"fixture")
    authority = FileAuthority(target, ())
    sqlite_safe_read.track_connection(main)
    try:
        with pytest.raises(HTTPException) as exc:
            files._pin_ticket_file(authority, lambda: (target, None))
        assert exc.value.status_code == 409
    finally:
        sqlite_safe_read.untrack_connection(main)


def test_ticket_size_cap_and_pinned_bytes(tmp_path):
    target = tmp_path.resolve() / "example.mp4"
    target.write_bytes(b"first")
    authority = FileAuthority(target, ())
    with pytest.raises(HTTPException) as exc:
        files._pin_ticket_file(authority, lambda: (target, 4))
    assert exc.value.status_code == 413
    with files._pin_ticket_file(authority, lambda: (target, None)) as stream:
        if os.name == "posix":
            target.rename(tmp_path / "original")
            target.write_bytes(b"other")
        assert stream.read() == b"first"


def test_stream_ticket_still_checks_managed_root(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "managed"
    root.mkdir()
    target = tmp_path.resolve() / "outside.mp4"
    target.write_bytes(b"fixture")
    policy = web_server_files.ManagedFilesPolicy(root, root, False)
    monkeypatch.setattr(web_server_files, "_managed_files_policy", lambda *a, **k: policy)
    monkeypatch.setattr(web_server_files, "_agent_container_path", lambda *a, **k: None)
    with pytest.raises(HTTPException) as exc:
        files._open_ticket_file(None, FileAuthority(target, ()), media_only=True)
    assert exc.value.status_code == 403
