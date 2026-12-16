"""Private state and diagnostic boundaries with disposable, local fixtures."""

import json
import os
import stat

import pytest


def test_external_fallback_keeps_profile_snapshots_separate(tmp_path, monkeypatch):
    from agent import secret_scope
    from gateway.platforms import _shared
    import hermes_constants

    monkeypatch.setattr(_shared, "_UNSCOPED_PROFILE_SECRETS", None)
    monkeypatch.setattr(secret_scope, "build_profile_secret_scope", lambda home: {"setting": home.name})
    for name in ("alpha", "beta"):
        monkeypatch.setattr(hermes_constants, "get_hermes_home", lambda: tmp_path / name)
        assert _shared._unscoped_profile_secrets()["setting"] == name


def test_pairing_rejects_non_leaf_platform(tmp_path, monkeypatch):
    from gateway import pairing

    monkeypatch.setattr(pairing, "PAIRING_DIR", tmp_path)
    store = pairing.PairingStore()
    for platform in ("../escape", "x/y", "x\\y", "x:drive"):
        with pytest.raises(ValueError):
            store._approved_path(platform)
        with pytest.raises(ValueError):
            store._pending_path(platform)


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks")
def test_metadata_reads_refuse_symlink(tmp_path):
    from gateway import pairing, status, whatsapp_identity

    data = tmp_path / "data"
    link = tmp_path / "lid-mapping-123.json"
    link.symlink_to(data)
    data.write_text(json.dumps({"pid": 42}))
    assert status._read_json_file(data) == {"pid": 42}
    assert status._read_json_file(link) is None
    assert pairing._load_json_file(link) == {}
    data.write_text('"456"')
    assert whatsapp_identity._read_mapping(tmp_path, "123") == ""


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_audio_writers_make_outputs_private(tmp_path):
    from speech.synthesis.delivery import _write_wav_bytes_as
    from speech.synthesis.providers import _write_bytes

    wav = tmp_path / "test.wav"
    for write in (lambda: _write_wav_bytes_as(b"sample", str(wav)),
                  lambda: _write_bytes(str(wav), b"sample")):
        wav.touch()
        wav.chmod(0o644)
        write()
        assert wav.read_bytes() == b"sample"
        assert stat.S_IMODE(wav.stat().st_mode) == 0o600


def test_discovery_errors_do_not_log_connection_details(monkeypatch, caplog):
    import requests
    from browser.session_cdp import resolve_cdp_override

    def fail(*args, **kwargs):
        raise ValueError("fixture-private-value")

    monkeypatch.setattr(requests, "get", fail)
    uri = "http://example.invalid"
    assert resolve_cdp_override(uri) == uri
    assert "fixture-private-value" not in caplog.text
    assert "ValueError" in caplog.text


def test_obligation_identity_separates_fields():
    from gateway.delivery_ledger import compute_obligation_id

    assert compute_obligation_id("a|b", "c", "d") != compute_obligation_id("a", "b|c", "d")


def test_interpreter_scan_and_spoken_symbols():
    from cron.lifecycle_guard import _PIPE_TO_INTERPRETER
    from speech.synthesis.text_normalize import normalize_symbols_for_tts

    assert _PIPE_TO_INTERPRETER.search("data | & sudo bash")
    assert not _PIPE_TO_INTERPRETER.search("data |" + " " * 20000 + "sort")
    assert normalize_symbols_for_tts("A🌐🚀☀B") == "AB"


def test_bad_credentials_resolution_does_not_inherit_environment(monkeypatch):
    from agent import secret_scope
    from terminal_backends.sudo import _transform_sudo_command

    def unavailable(*args):
        raise RuntimeError("unavailable")

    monkeypatch.setenv("SUDO_PASSWORD", "unrelated-profile-placeholder")
    monkeypatch.setattr(secret_scope, "get_secret", unavailable)
    assert _transform_sudo_command("sudo true")[1] is None


@pytest.mark.asyncio
async def test_webhook_logs_only_counts(caplog):
    import logging
    from gateway.platforms.msgraph_webhook import MSGraphWebhookAdapter
    from gateway.platforms.webhook import WebhookAdapter

    with caplog.at_level(logging.DEBUG):
        args = ("private-recipient", "private-reply")
        await MSGraphWebhookAdapter.send(None, *args)
        await WebhookAdapter._deliver_to(None, {"deliver": "log"}, *args)
    assert "13 chars" in caplog.text
    assert all(value not in caplog.text for value in args)


def test_no_lock_created_by_probe(tmp_path):
    from gateway.status import is_gateway_runtime_lock_active

    path = tmp_path / "gateway.lock"
    assert not is_gateway_runtime_lock_active(path)
    assert not path.exists()


def test_mapping_paths_are_single_bounded_identifiers(tmp_path, monkeypatch):
    from gateway import whatsapp_identity

    def unexpected_read(path):
        pytest.fail("invalid identifier reached the filesystem")

    with monkeypatch.context() as patch:
        patch.setattr(whatsapp_identity, "read_metadata", unexpected_read)
        for invalid in ("", "../outside", "a/b", "a\\b", "123_reverse", "１２３", "lid-mapping-" * 5000):
            assert whatsapp_identity._read_mapping(tmp_path, invalid) == ""

    (tmp_path / "lid-mapping-123_reverse.json").write_text('"456"', encoding="utf-8-sig")
    assert whatsapp_identity._read_mapping(tmp_path, "123", reverse=True) == "456"
    assert whatsapp_identity._read_mapping(tmp_path, "123") == ""


def test_single_profile_routes_require_registered_home(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import hermes_constants
    from hermes_cli import profiles
    from gateway.platforms import api_server, webhook

    home = tmp_path / "worker"
    home.mkdir()
    (tmp_path / "other").mkdir()
    monkeypatch.setattr(hermes_constants, "get_hermes_home", lambda: home)
    monkeypatch.setattr(profiles, "_get_profiles_root", lambda: tmp_path)
    adapter = SimpleNamespace(gateway_runner=None)

    for module, cls in ((api_server, api_server.APIServerAdapter), (webhook, webhook.WebhookAdapter)):
        def resolve(name):
            request = SimpleNamespace(match_info={"profile": name})
            return cls._resolve_request_profile(adapter, request)

        assert resolve("worker") is None
        for rejected in ("other", "../worker", "other/../worker", "absent"):
            assert resolve(rejected) is module._PROFILE_REJECTED
        # A missing entry cannot be selected just by spelling the current home.
        home.rmdir()
        assert resolve("worker") is module._PROFILE_REJECTED
        home.mkdir()


def test_mapping_opens_checked_absolute_path_only(tmp_path, monkeypatch):
    from pathlib import Path
    from gateway import whatsapp_identity

    opened = []

    def record_read(path):
        opened.append(path)
        return '"456"'

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(whatsapp_identity, "read_metadata", record_read)
    assert whatsapp_identity._read_mapping(Path("session"), "123") == "456"
    assert whatsapp_identity._read_mapping(Path("session/../other"), "123") == ""
    assert opened == [Path.cwd() / "session" / "lid-mapping-123.json"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks")
@pytest.mark.parametrize("linked", ["cron", "cron/output", "cron/output/job"])
def test_delivery_rejects_linked_directories_before_mkdir(tmp_path, monkeypatch, linked):
    from gateway import delivery

    home, outside = tmp_path / "home", tmp_path / "outside"
    outside.mkdir()
    link = home / linked
    link.parent.mkdir(parents=True)
    link.symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(delivery, "get_hermes_home", lambda: home)
    router = delivery.DeliveryRouter(delivery.GatewayConfig())
    with pytest.raises(PermissionError):
        router._deliver_local("sample", "job", None, None)
    if linked != "cron/output/job":
        with pytest.raises(PermissionError):
            router._save_full_output("sample", "job")
    assert not list(outside.iterdir())


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlinks")
def test_delivery_allows_linked_home_but_rejects_linked_leaf(tmp_path, monkeypatch):
    from datetime import datetime
    from pathlib import Path
    from types import SimpleNamespace
    from gateway import delivery

    root, home = tmp_path / "root", tmp_path / "home"
    root.mkdir()
    home.symlink_to(root, target_is_directory=True)
    monkeypatch.setattr(delivery, "get_hermes_home", lambda: home)
    monkeypatch.setattr(delivery, "datetime", SimpleNamespace(now=lambda: datetime(2026, 1, 1)))
    router = delivery.DeliveryRouter(delivery.GatewayConfig())
    output = Path(router._deliver_local("sample", "job", None, None)["path"])
    assert "sample" in output.read_text()
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    private = tmp_path / "outside"
    output.unlink()
    output.symlink_to(private)
    with pytest.raises(PermissionError):
        router._deliver_local("sample", "job", None, None)
    assert not private.exists()
    assert router._save_full_output("sample", "job").read_text() == "sample"


def test_media_denies_normalized_home_and_rejects_parent_in_candidate(tmp_path, monkeypatch):
    from gateway.platforms import base
    from gateway import media_policy

    home = tmp_path / "private"
    home.mkdir()
    (tmp_path / "other").mkdir()
    store = home / "auth.json"
    store.write_text("{}")
    public = tmp_path / "report.txt"
    public.write_text("sample")
    monkeypatch.setattr(base, "get_hermes_home", lambda: tmp_path / "other" / ".." / "private")
    monkeypatch.setattr(base, "_media_delivery_allowed_roots", lambda: [])
    monkeypatch.setattr(media_policy, "media_delivery_strict", lambda: False)
    assert base.validate_media_delivery_path(str(public)) == str(public.resolve())
    assert base.validate_media_delivery_path(str(store)) is None
    assert base.validate_media_delivery_path(str(home / ".." / public.name)) is None


def test_authority_matches_only_normalized_served_home(tmp_path):
    from types import SimpleNamespace
    from gateway.session_authorities import SessionAuthorities, authority_for_home

    home = tmp_path / "worker"
    home.mkdir()
    registry = SessionAuthorities(home)
    authority = object()
    registry.add(home, authority)
    runner = SimpleNamespace(session_authorities=registry)
    assert authority_for_home(runner, home / ".." / "worker") is authority
    assert authority_for_home(runner, home / ".." / "foreign") is None


def test_runtime_metadata_uses_normalized_process_home(tmp_path, monkeypatch):
    from gateway import status
    from gateway.runtime_ownership import ProfileOwnership

    profiles = tmp_path / "profiles"
    (profiles / "x").mkdir(parents=True)
    home = profiles / "worker"
    home.mkdir()
    monkeypatch.setenv("HGNULL_HOME", str(profiles / "x" / ".." / "worker"))
    ownership = ProfileOwnership()
    try:
        ownership.reserve([status._get_process_hermes_home()])
        assert status._get_pid_path().parent == home.resolve()
        assert status._get_runtime_status_path().parent == home.resolve()
        assert status._read_gateway_lock_record()["hermes_home"] == str(home.resolve())
    finally:
        ownership.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX directory descriptors")
@pytest.mark.parametrize("route", ["full", "local", "capped", "chunked"])
@pytest.mark.parametrize("replacement", ["link", "different_file"])
def test_delivery_parent_swap_cannot_redirect_publish(tmp_path, monkeypatch, route, replacement):
    from types import SimpleNamespace
    from gateway import delivery

    output = tmp_path / "cron" / "output"
    outside = tmp_path / "outside"
    outside.mkdir()
    original_replace = os.replace
    visible_parent = output / "job" if route == "local" else output

    def swap_then_publish(source, target, **kwargs):
        output.rename(tmp_path / "original")
        if replacement == "link":
            output.symlink_to(outside, target_is_directory=True)
        else:
            visible_parent.mkdir(parents=True)
            (visible_parent / target).write_text("different")
        return original_replace(source, target, **kwargs)

    monkeypatch.setattr(delivery, "get_hermes_home", lambda: tmp_path)
    router = delivery.DeliveryRouter(delivery.GatewayConfig())
    monkeypatch.setattr(os, "replace", swap_then_publish)
    content = "sample" * 1000
    if route == "chunked":
        adapter = SimpleNamespace(splits_long_messages=True)
        assert router._cap_oversized_output(adapter, content, "job") == content
    else:
        with pytest.raises(OSError, match="destination changed"):
            if route == "local":
                router._deliver_local(content, "job", None, None)
            elif route == "capped":
                router._cap_oversized_output(SimpleNamespace(), content, "job")
            else:
                router._save_full_output(content, "job")
    assert not list(outside.iterdir())
    saved, = (tmp_path / "original").rglob("*.md" if route == "local" else "*.txt")
    assert content in saved.read_text()
    if replacement == "different_file":
        assert (visible_parent / saved.name).read_text() == "different"


def test_capped_delivery_still_retries_transient_write_failure(tmp_path, monkeypatch):
    from gateway import delivery

    monkeypatch.setattr(delivery, "get_hermes_home", lambda: tmp_path)
    router = delivery.DeliveryRouter(delivery.GatewayConfig())
    save = router._save_full_output
    attempts = []

    def fail_once(content, job):
        attempts.append(job)
        if len(attempts) == 1:
            raise OSError("transient failure")
        return save(content, job)

    monkeypatch.setattr(router, "_save_full_output", fail_once)
    content = "sample" * 1000
    capped = router._cap_oversized_output(object(), content, "job")
    saved, = (tmp_path / "cron" / "output").glob("job_*.txt")
    assert str(saved) in capped
    assert saved.read_text() == content
    assert attempts == ["job", "job"]
