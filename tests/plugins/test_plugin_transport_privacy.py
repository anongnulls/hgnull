"""Offline regression checks for sensitive transport data."""

import base64
import hmac
import json
import logging
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest


def test_a2a_storage_scrubs_both_directions(monkeypatch, tmp_path):
    from plugins.platforms.a2a import protocol, security

    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    marker = "placeholder-for-private-data"
    message = f"hello Bearer {marker} https://example.invalid/?access_token={marker}"
    for role in ("user", "agent"):
        protocol.persist_message("ctx", role, message, "task", "input")
    security.audit("inbound", "peer", "task", message)
    audit = tmp_path / "a2a_audit.jsonl"
    conversation = protocol._conv_path("ctx")
    for path in (audit, conversation):
        assert marker not in path.read_text()
        if os.name == "posix":
            assert path.stat().st_mode & 0o077 == 0
    assert "hello" not in audit.read_text()
    assert json.loads(audit.read_text())["task_id"] == "task"
    history = protocol.load_conversation("ctx")
    assert [row["role"] for row in history] == ["user", "agent"]
    assert all("hello" in row["text"] for row in history)
    assert protocol.logged_input("ctx", "input")


@pytest.mark.skipif(os.name != "posix", reason="POSIX log permissions")
def test_a2a_storage_restricts_legacy_files_and_skips_aliases(monkeypatch, tmp_path):
    from plugins.platforms.a2a import protocol, security

    monkeypatch.setenv("HGNULL_HOME", str(tmp_path))
    path = protocol._conv_path("ctx")
    path.parent.mkdir()
    path.touch()
    path.chmod(0o644)
    protocol.stamp_owner("ctx", "peer")
    assert path.stat().st_mode & 0o077 == 0
    before = path.read_bytes()
    (tmp_path / "a2a_audit.jsonl").symlink_to(path)
    security.audit("inbound", "peer", "task", "message")
    protocol._conv_path("alias").hardlink_to(path)
    protocol.persist_message("alias", "user", "message")
    assert path.read_bytes() == before


def test_a2a_signer_diagnostic_omits_configuration(tmp_path, caplog):
    from plugins.platforms.a2a.card_signature import load_trusted_signers

    missing = tmp_path / "private-signing-config"
    assert load_trusted_signers(str(missing)) == {}
    assert "A2A_TRUSTED_SIGNERS" in caplog.text
    assert missing.name not in caplog.text


@pytest.mark.asyncio
async def test_sms_listener_diagnostic_omits_configuration(monkeypatch, caplog):
    from gateway.config import PlatformConfig
    from plugins.platforms.sms import adapter

    monkeypatch.setenv("HGNULL_ALLOW_AMBIENT_AUTH", "1")
    monkeypatch.setenv("SMS_WEBHOOK_HOST", "placeholder.invalid")
    monkeypatch.setenv("SMS_WEBHOOK_URL", "https://example.invalid/sms")
    monkeypatch.setenv("TWILIO_PHONE_NUMBER", "+15550001234")
    monkeypatch.setattr("gateway.platforms.shared_ingress.bind_listener", AsyncMock())
    monkeypatch.setattr(adapter, "_new_session", AsyncMock)
    sms = adapter.SmsAdapter(PlatformConfig(enabled=True))
    with caplog.at_level(logging.INFO):
        assert await sms.connect()
        await sms.disconnect()
    assert "placeholder.invalid" not in caplog.text
    assert "1234" not in caplog.text


@pytest.mark.asyncio
async def test_a2a_listener_diagnostic_omits_configuration(monkeypatch, caplog):
    from gateway.config import PlatformConfig
    from plugins.platforms.a2a import adapter

    monkeypatch.setattr(adapter, "_http_server_class", MagicMock())
    monkeypatch.setattr(adapter, "_daemon_thread", MagicMock())
    service = adapter.A2AAdapter(PlatformConfig(enabled=True))
    service.agent_name = "private-agent-name"
    with caplog.at_level(logging.INFO):
        assert await service.connect()
        await service.disconnect()
    assert service.agent_name not in caplog.text


def test_google_account_scope_is_process_keyed(monkeypatch):
    from plugins.model_providers.google import account_client

    subject = SimpleNamespace(_explicit_account_scope=None, api_key="fixture")
    scope = account_client.GoogleAccountClient._account_scope
    first = scope(subject)
    assert first and first == scope(subject)
    monkeypatch.setattr("agent.fingerprints._PROCESS_KEY", bytes(32))
    assert first != scope(subject)
    subject.api_key = ""
    assert scope(subject) == ""
    subject._explicit_account_scope = "account"
    assert scope(subject) == "account"


def test_google_surface_guidance_requires_matching_host():
    from plugins.model_providers.google.native_adapter import wrong_gemini_surface_guidance

    host = "generativelanguage.googleapis.com"

    def guidance(url):
        return wrong_gemini_surface_guidance(url, "AQ.fixture", "PERMISSION_DENIED")

    assert guidance(f"https://{host}/v1beta")
    assert not guidance(f"https://{host}.example.invalid")
    assert not guidance(f"https://example.invalid/{host}")
    assert not guidance(f"https://{host}@example.invalid")
    assert not guidance("https://example.invalid/aiplatform.googleapis.com")


def test_sms_signature_rejects_malformed_input():
    from plugins.platforms.sms.adapter import SmsAdapter

    adapter = object.__new__(SmsAdapter)
    adapter._auth_token = "fixture"
    url = "https://example.invalid"
    tag = hmac.digest(b"fixture", url.encode("ascii"), "sha1")
    valid = base64.b64encode(tag).decode("ascii")
    assert adapter._check_signature(url, {}, valid)
    assert not adapter._check_signature(url, {"Body": "changed"}, valid)
    for signature in ("", "not-base64", "λ", valid + "=", base64.b64encode(tag[:-1]).decode()):
        assert not adapter._check_signature(url, {}, signature)
