from __future__ import annotations

import pytest

from agent import provider_media


def _save_video(url: str, **kwargs):
    return provider_media.save_url(
        "videos",
        url,
        prefix="provider-test",
        timeout=30,
        max_bytes=1024,
        chunk_size=64,
        content_types={"video/mp4": "mp4"},
        url_extensions=("mp4",),
        default_extension="mp4",
        label="Video",
        empty_error="empty: {url}",
        **kwargs,
    )


def _stub_fetch(monkeypatch, handler):
    """Route save_url's fetch through an httpx MockTransport and stub the URL
    policy check — SSRF behavior has dedicated tests in test_save_url_image.py;
    these pin the streaming/content-type/headers contract."""
    import httpx

    monkeypatch.setattr("utils.url_safety.is_safe_url", lambda url: True)
    monkeypatch.setattr(
        "utils.url_safety.create_ssrf_safe_client",
        lambda **kw: httpx.Client(transport=httpx.MockTransport(handler), **kw),
    )


def test_save_url_forwards_headers_and_streams_to_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path / ".hermes"))
    calls = []

    import httpx

    def handler(request):
        calls.append(request)
        return httpx.Response(200, headers={"Content-Type": "video/mp4"}, content=b"clip")

    _stub_fetch(monkeypatch, handler)

    path = _save_video(
        "https://api.example/videos/job/content",
        headers={"Authorization": "Bearer test"},
        require_known_content_type=True,
    )

    assert path.read_bytes() == b"clip"
    assert path.suffix == ".mp4"
    assert len(calls) == 1
    assert str(calls[0].url) == "https://api.example/videos/job/content"
    assert calls[0].headers["Authorization"] == "Bearer test"


def test_save_url_strict_content_type_rejects_non_video(monkeypatch, tmp_path):
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path / ".hermes"))
    import httpx

    _stub_fetch(
        monkeypatch,
        lambda request: httpx.Response(200, headers={"Content-Type": "text/html"}, content=b"not a video"),
    )

    with pytest.raises(ValueError, match="unexpected Content-Type text/html"):
        _save_video(
            "https://api.example/videos/job/content",
            require_known_content_type=True,
        )

    assert not list(provider_media.cache_dir("videos").iterdir())


def test_save_url_redirect_scopes_caller_headers_to_first_hop_and_fails_closed(monkeypatch, tmp_path):
    """Caller auth headers (provider base_url fetches) go to the first hop only — a
    redirect target must never receive them — and a 3xx without ``Location`` is an
    error, never a cached body."""
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path / ".hermes"))
    calls = []

    import httpx

    def handler(request):
        calls.append(request)
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/final"})
        if request.url.path == "/no-location":
            return httpx.Response(302, content=b"<html>3xx body</html>")
        return httpx.Response(200, headers={"Content-Type": "video/mp4"}, content=b"clip")

    _stub_fetch(monkeypatch, handler)

    path = _save_video(
        "https://api.example/start",
        headers={"Authorization": "Bearer test"},
        require_known_content_type=True,
    )

    assert path.read_bytes() == b"clip"
    assert len(calls) == 2
    assert calls[0].headers.get("Authorization") == "Bearer test"
    assert calls[1].headers.get("Authorization") is None

    with pytest.raises(ValueError, match="without a Location"):
        _save_video("https://api.example/no-location", require_known_content_type=True)
    assert list(provider_media.cache_dir("videos").iterdir()) == [path]


def test_save_url_trusted_origin_skips_private_check_on_first_hop_only(monkeypatch, tmp_path):
    """``trusted_origin=True`` (the caller built the URL from the operator's own
    provider ``base_url``) must let a LAN/loopback relay serve the first hop, but the
    cloud-metadata floor still applies and every redirect target is re-validated in
    full — a relay cannot bounce us to another internal address."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    monkeypatch.setenv("HGNULL_HOME", str(tmp_path / ".hermes"))
    monkeypatch.delenv("HGNULL_ALLOW_PRIVATE_URLS", raising=False)
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append((self.path, self.headers.get("Authorization")))
            if self.path == "/bounce":
                self.send_response(302)
                self.send_header("Location", "/content")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.end_headers()
            self.wfile.write(b"clip")

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"

        path = _save_video(f"{base}/content", headers={"Authorization": "Bearer test"},
                           require_known_content_type=True, trusted_origin=True)
        assert path.read_bytes() == b"clip"
        assert hits == [("/content", "Bearer test")]

        with pytest.raises(ValueError, match="SSRF safety check"):
            _save_video(f"{base}/bounce", headers={"Authorization": "Bearer test"},
                        require_known_content_type=True, trusted_origin=True)
        assert hits[1:] == [("/bounce", "Bearer test")]  # hop 2 (loopback) refused before connecting

        with pytest.raises(ValueError, match="always-blocked"):
            _save_video("http://169.254.169.254/latest/meta-data", trusted_origin=True)
        assert len(hits) == 2
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("managed, expected_dir, expected_file", [(False, 0o700, 0o600), (True, 0o770, 0o660)])
def test_media_sharing_is_managed_only_and_exclusive(monkeypatch, tmp_path, managed, expected_dir, expected_file):
    import os
    import stat
    import httpx

    if os.name != "posix":
        pytest.skip("POSIX mode bits")
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    monkeypatch.setenv("HGNULL_MANAGED", "nixos" if managed else "false")
    _stub_fetch(monkeypatch, lambda request: httpx.Response(200, headers={"Content-Type": "video/mp4"}, content=b"clip"))
    previous = os.umask(0o007)
    try:
        path = provider_media.save_bytes("generated/images", b"first", prefix="sample", extension="png")
        stream = _save_video("https://api.example/media")
        for saved in (path, stream):
            assert stat.S_IMODE(saved.parent.stat().st_mode) & 0o777 == expected_dir
            assert stat.S_IMODE(saved.stat().st_mode) == expected_file
        monkeypatch.setattr(provider_media, "cache_path", lambda *args: path)
        with pytest.raises(FileExistsError):
            provider_media.save_bytes("generated/images", b"second", prefix="sample", extension="png")
        assert path.read_bytes() == b"first"
    finally:
        os.umask(previous)


@pytest.mark.parametrize("without_proc", [False, True])
def test_parallel_managed_saves_never_change_process_umask(monkeypatch, tmp_path, without_proc):
    import os
    import stat
    from concurrent.futures import ThreadPoolExecutor
    from hermes_cli.backup_restore import _default_new_file_mode
    from utils import files

    if os.name != "posix":
        pytest.skip("POSIX mode bits")
    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    monkeypatch.setenv("HGNULL_MANAGED", "nixos")
    if without_proc:
        def no_proc(*args, **kwargs):
            raise FileNotFoundError
        monkeypatch.setattr(files, "open", no_proc, raising=False)

    def save(n):
        return provider_media.save_bytes("generated/images", b"sample", prefix=f"image{n}", extension="png")

    previous = os.umask(0o007)
    try:
        with monkeypatch.context() as guarded:
            guarded.setattr(os, "umask", lambda *_: pytest.fail("worker changed the process umask"))
            with ThreadPoolExecutor(max_workers=2) as pool:
                saved = list(pool.map(save, range(4)))
            assert _default_new_file_mode() == 0o660
            for path in saved:
                assert stat.S_IMODE(path.stat().st_mode) == 0o660
                assert path.read_bytes() == b"sample"
    finally:
        os.umask(previous)
