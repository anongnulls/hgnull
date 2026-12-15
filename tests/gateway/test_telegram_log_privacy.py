"""Log records must be safe before any formatter or handler sees them."""

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gateway.config import PlatformConfig
from plugins.platforms.telegram import (
    standalone,
    telegram_media_retry,
    telegram_network,
    telegram_status_indicator,
)
from plugins.platforms.telegram.adapter import TelegramAdapter
from plugins.platforms.telegram.telegram_send_errors import classify_send_exception


def _check_logs(caplog, marker):
    hits = [
        record
        for record in caplog.records
        if record.name.startswith("plugins.platforms.telegram")
    ]
    assert any(marker in record.getMessage() for record in hits)
    for record in hits:
        assert record.exc_info is None
        assert "private-fixture" not in repr(record.args)
        assert "private-fixture" not in record.getMessage()


def test_send_failure_keeps_exception_details_out_of_logs(caplog):
    error = RuntimeError("private-fixture provider diagnostic")
    result = classify_send_exception(SimpleNamespace(name="Telegram"), error)
    assert not result.success
    _check_logs(caplog, "Failed to send Telegram message")


def test_transport_diagnostic_retains_category_only():
    error = ConnectionError("private-fixture proxy route")
    assert telegram_network._describe_transport_error(error) == "ConnectionError"


def test_ambiguous_upload_does_not_log_file_or_error(caplog, monkeypatch):
    monkeypatch.setattr(
        telegram_media_retry, "request_may_have_delivered", lambda _: True
    )
    result = telegram_media_retry.unconfirmed_media_result(
        TimeoutError("private-fixture error"), "photo private-fixture.jpg"
    )
    assert result.raw_response["ambiguous"]
    _check_logs(caplog, "unconfirmed")


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [True, False])
async def test_bot_status_never_logs_profile_or_exception(caplog, monkeypatch, fails):
    status = "private-fixture status"
    bot = SimpleNamespace(
        set_my_short_description=AsyncMock(
            side_effect=ValueError("private-fixture failure") if fails else None
        )
    )
    adapter = SimpleNamespace(
        name="Telegram",
        _bot=bot,
        _status_indicator_enabled=True,
        _status_online_text=status,
    )
    monkeypatch.setattr(telegram_status_indicator, "_capture_original", AsyncMock())
    with caplog.at_level(logging.DEBUG):
        await telegram_status_indicator.set_status_indicator(adapter, True)
    bot.set_my_short_description.assert_awaited_once_with(short_description=status)
    _check_logs(caplog, "status indicator")


@pytest.mark.asyncio
async def test_failed_index_does_not_echo_arbitrary_ids(caplog, monkeypatch):
    monkeypatch.setattr(
        "gateway.rich_sent_store.record_async", AsyncMock(return_value=False)
    )
    await TelegramAdapter._record_sent_text(
        "1", "private-fixture-id", "private-fixture message"
    )
    _check_logs(caplog, "failed to index sent message")


def test_standalone_media_failure_omits_file_and_details(caplog):
    warnings = []
    standalone._record_media_failure(
        RuntimeError("private-fixture failure"), "private-fixture.jpg", warnings, None
    )
    assert len(warnings) == 1
    _check_logs(caplog, "media upload failed")


def test_topic_drops_omit_opaque_ids_and_allowlist(caplog):
    adapter = TelegramAdapter(
        PlatformConfig(
            enabled=True, extra={"allowed_topics": ["private-fixture-allowed"]}
        )
    )
    message = SimpleNamespace(chat=SimpleNamespace(id="private-fixture-chat"))
    with caplog.at_level(logging.INFO):
        for _ in range(2):
            assert (
                adapter._topic_gates_pass(
                    "private-fixture-topic", warn_non_numeric=True, message=message
                )
                is False
            )
    _check_logs(caplog, "not in allowed_topics")
    assert caplog.text.count("not in allowed_topics") == 1
