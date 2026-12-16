"""Local file-ticket checks with synthetic files and no network shares."""

import asyncio
import contextlib
import ntpath
import os
from pathlib import PureWindowsPath
from types import SimpleNamespace

import anyio
import pytest
from fastapi import HTTPException

from hermes_cli import sqlite_safe_read, web_paths, web_server_files
from hermes_cli.web_routers import files
from hermes_cli.web_server_file_tickets import FileAuthority


@pytest.mark.asyncio
async def test_session_and_decode_fallback_refuse_unc_before_lookup(monkeypatch):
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
        monkeypatch.setattr(module, "os", SimpleNamespace(
            name="nt", path=ntpath, sep="\\", listdrives=lambda: ["C:\\"],
        ))
        monkeypatch.setattr(module, "Path", MediaPath)
    monkeypatch.setattr(local, "_msys_to_windows_path", lambda name: name)
    monkeypatch.setattr(web_server_files, "_agent_container_path", lambda *a, **k: None)
    monkeypatch.setattr(web_server_files, "_is_unmapped_container_path", lambda *a, **k: False)
    monkeypatch.setattr(files, "_fs_profile_home", lambda profile: None)
    monkeypatch.setattr(files, "_agent_path_scope", lambda _: contextlib.nullcontext())
    monkeypatch.setattr(files, "_session_workspace", lambda *a: ("", ""))
    raw = "C:/media/video%20clip.mp4"
    session_path = await files._fs_download_path(raw, None, "example", session={})
    assert session_path == MediaPath("C:/media/video clip.mp4")
    assert ("exists", MediaPath(raw)) in probes
    assert ("exists", session_path) in probes
    assert web_server_files._fs_path(raw, decode_fallback=False) == MediaPath(raw)
    probes.clear()
    share = "//127.0.0.1/media/"
    for path in (share + "video%20clip.mp4", "%2F%2F127.0.0.1/media/clip.mp4",
                 "/%5C127.0.0.1/media/clip.mp4", "%5c%5c127.0.0.1%5cmedia%5cclip.mp4"):
        with pytest.raises(HTTPException) as exc:
            await files._fs_download_path(path, None, "example", session={"cwd": "C:/media"})
        assert exc.value.status_code == 400
        with pytest.raises(HTTPException):
            web_server_files._decoded_candidate(path, cwd="C:/media")
    for value in (share + "%2e%2e/video%20clip.mp4", share + "a%5c..%5cvideo%20clip.mp4"):
        assert web_server_files._decoded_candidate(value) is None
    monkeypatch.setattr(files, "_session_workspace", lambda *a: pytest.fail("share cwd was probed"))
    with pytest.raises(HTTPException) as exc:
        await files._fs_download_path("clip.mp4", None, "example", session={"cwd": share})
    assert exc.value.status_code == 400
    assert not probes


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
    monkeypatch.setenv("HGNULL_DASHBOARD_FILES_ROOT", str(root))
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
    monkeypatch.setenv("HGNULL_DASHBOARD_FILES_ROOT", str(root))
    monkeypatch.setattr(web_server_files, "_agent_container_path", lambda *a, **k: None)
    with pytest.raises(HTTPException) as exc:
        files._open_ticket_file(None, FileAuthority(target, ()), media_only=True)
    assert exc.value.status_code == 403


async def _direct_response(monkeypatch, target, route="stream"):
    monkeypatch.setenv("HGNULL_DASHBOARD_FILES_ROOT", str(target.parent))
    monkeypatch.setattr(files, "_is_local_sensitive_path", lambda path: False)
    monkeypatch.setattr(files, "_remote_fs_backend", lambda *a: None)
    request = SimpleNamespace(state=SimpleNamespace(), headers={})
    if route == "workspace":
        return await files.fs_download(str(target), request)
    if route == "attachment":
        return await files.download_managed_file(request, str(target))
    return await files.stream_managed_file(request, str(target))


async def _dispatch(response, *, method="GET", byte_range=None, on_start=None):
    events = []
    headers = [] if byte_range is None else [(b"range", byte_range)]

    async def send(event):
        events.append(event)
        if on_start and event["type"] == "http.response.start":
            on_start()

    scope = {"type": "http", "method": method, "asgi": {"spec_version": "2.4"}, "headers": headers,
             "extensions": {"http.response.pathsend": {}}}
    await response(scope, None, send)
    assert all(event["type"] != "http.response.pathsend" for event in events)
    return events[0]["status"], dict(events[0]["headers"]), b"".join(event["body"] for event in events[1:])


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["stream", "attachment", "workspace"])
@pytest.mark.parametrize("swap", ["before-open", "during-check"])
async def test_direct_response_refuses_replaced_file(tmp_path, monkeypatch, route, swap):
    target = tmp_path.resolve() / "clip.mp4"
    replacement = target.with_name("replacement.mp4")
    target.write_bytes(b"first")
    replacement.write_bytes(b"different")
    response = await _direct_response(monkeypatch, target, route)
    if swap == "before-open":
        os.replace(replacement, target)
    else:
        @contextlib.contextmanager
        def replace_at_admission(path, *, what):
            assert path == target and what == "serve"
            os.replace(replacement, target)
            yield

        monkeypatch.setattr(files, "offline_file_access", replace_at_admission)
    with pytest.raises(HTTPException) as exc:
        await _dispatch(response, byte_range=b"bytes=1-3")
    assert exc.value.status_code == 403
    assert not replacement.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["stream", "attachment", "workspace"])
async def test_direct_response_checks_database_at_open(tmp_path, monkeypatch, route):
    target = tmp_path.resolve() / "clip.mp4"
    target.write_bytes(b"first")
    response = await _direct_response(monkeypatch, target, route)
    sqlite_safe_read.track_connection(target)
    try:
        with pytest.raises(HTTPException) as exc:
            await _dispatch(response, method="HEAD")
        assert exc.value.status_code == 409
    finally:
        sqlite_safe_read.untrack_connection(target)


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["body", "range", "head", "invalid", "disconnect", "cancel", "setup"])
async def test_direct_response_descriptor_headers_and_cleanup(tmp_path, monkeypatch, outcome):
    target = tmp_path.resolve() / "clip.mp4"
    target.write_bytes(b"first")
    response = await _direct_response(monkeypatch, target)
    handles = []
    original = files.open_regular

    def track_open(path):
        handles.append(original(path))
        return handles[-1]

    def after_open():
        if outcome == "disconnect":
            raise ConnectionResetError
        if outcome == "cancel":
            raise asyncio.CancelledError
        if os.name == "posix":
            target.rename(target.with_name("original"))
            target.write_bytes(b"different")

    monkeypatch.setattr(files, "open_regular", track_open)
    if outcome == "setup":
        def fail_wrap(handle):
            raise OSError("setup failure")

        monkeypatch.setattr(anyio, "wrap_file", fail_wrap)
        with pytest.raises(OSError, match="setup failure"):
            await _dispatch(response)
    elif outcome in {"disconnect", "cancel"}:
        with pytest.raises(ConnectionResetError if outcome == "disconnect" else asyncio.CancelledError):
            await _dispatch(response, on_start=after_open)
    else:
        byte_range = {"range": b"bytes=1-3", "invalid": b"bytes=50-60"}.get(outcome)
        status, headers, body = await _dispatch(
            response, method="HEAD" if outcome == "head" else "GET", byte_range=byte_range, on_start=after_open,
        )
        if outcome == "invalid":
            assert status == 416 and headers[b"content-range"] == b"bytes */5"
        else:
            assert headers[b"content-type"] == b"video/mp4"
            assert headers[b"x-content-type-options"] == b"nosniff"
            assert headers[b"content-disposition"].startswith(b"inline;")
            assert headers[b"etag"] and headers[b"last-modified"]
            if outcome == "range":
                assert (status, body, headers[b"content-range"]) == (206, b"irs", b"bytes 1-3/5")
            else:
                assert status == 200 and headers[b"content-length"] == b"5"
                assert body == (b"" if outcome == "head" else b"first")
    assert len(handles) == 1 and handles[0].closed


@pytest.fixture
def search_only_ancestor(tmp_path):
    if not (hasattr(os, "O_PATH") or hasattr(os, "O_SEARCH")):
        pytest.skip("platform lacks search-only directory handles")
    root = tmp_path.resolve() / "search-only"
    folder = root / "files"
    folder.mkdir(parents=True)
    root.chmod(0o111)
    try:
        if os.access(root, os.R_OK):
            pytest.skip("process can bypass directory read permissions")
        with pytest.raises(PermissionError):
            os.listdir(root)
        yield folder
    finally:
        root.chmod(0o700)


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["stream", "attachment", "workspace"])
async def test_direct_response_through_search_only_ancestor(search_only_ancestor, monkeypatch, route):
    target = search_only_ancestor / "clip.mp4"
    target.write_bytes(b"first")
    assert target.read_bytes() == b"first"
    response = await _direct_response(monkeypatch, target, route)
    status, headers, body = await _dispatch(response, byte_range=b"bytes=1-3")
    assert (status, headers[b"content-range"], body) == (206, b"bytes 1-3/5", b"irs")


def test_pinned_save_and_upload_through_search_only_ancestor(search_only_ancestor):
    from hermes_cli.web_routers.transfer import _append

    target = search_only_ancestor / "notes.txt"
    web_paths.save_text(target, "new", None)
    web_paths.save_text(target, "saved", target.stat())
    assert target.read_text() == "saved"
    upload = search_only_ancestor / "upload"
    assert _append(upload, 0, b"one", True) == 3
    assert _append(upload, 3, b"two", False) == 6
    assert upload.read_bytes() == b"onetwo"
