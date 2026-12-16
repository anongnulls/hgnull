"""Authenticated catalog limits must drive context decisions without reaching log records."""

import logging
from types import SimpleNamespace


_WINDOW = 135791
_MARKER = "private-fixture"


def _assert_private(caplog):
    assert caplog.records
    for record in caplog.records:
        for text in (record.getMessage(), repr(record.args)):
            assert _MARKER not in text
            assert str(_WINDOW) not in text and f"{_WINDOW:,}" not in text


def test_catalog_cap_is_applied_and_cached_privately(monkeypatch, caplog):
    from agent import model_metadata as metadata

    monkeypatch.setattr(metadata, "_resolve_codex_oauth_context_length_with_source", lambda model: (900000, "live"))
    monkeypatch.setattr(metadata, "is_codex_context_variant", lambda model: True)
    monkeypatch.setattr(metadata, "_fetch_codex_oauth_context_lengths_with_source", lambda *args: ({}, False))
    monkeypatch.setattr(metadata, "_cached_codex_catalog_max", lambda *args: _WINDOW)
    monkeypatch.setattr(metadata, "_load_context_cache_document", lambda: {})
    saved = {}
    monkeypatch.setattr(metadata, "_write_context_cache", lambda cache, confirmed: saved.update(cache))
    url = "https://example.invalid"
    with caplog.at_level(logging.INFO, logger="agent.model_metadata"):
        limit = metadata._resolve_custom_codex_route_context_length(_MARKER, url, _MARKER, "custom")
        metadata.save_context_length(_MARKER, url, -limit)
        assert not saved
        metadata.save_context_length(_MARKER, url, limit)
    assert limit == _WINDOW and list(saved.values()) == [_WINDOW]
    _assert_private(caplog)


def test_compressor_records_threshold_changes_without_reporting_catalog_values(monkeypatch, caplog):
    from agent import conversation_compression, turn_context_compaction
    from agent.context_compressor import ContextCompressor

    compressor = SimpleNamespace(
        _log_init_summary=True, _resolved_context_length=_WINDOW, context_length=_WINDOW * 2,
        threshold_tokens=200000, threshold_percent=0.8, summary_target_ratio=0.2, tail_token_budget=5000,
    )
    notices = []
    agent = SimpleNamespace(
        context_compressor=compressor, model=_MARKER, session_id=_MARKER, _emit_warning=notices.append,
        _compress_context=lambda messages, *args, **kwargs: (messages, ""),
    )
    monkeypatch.setattr(turn_context_compaction, "automatic_compaction_status_message", lambda *a, **kw: "")
    monkeypatch.setattr(turn_context_compaction, "compression_skipped_due_to_lock", lambda _agent: True)
    out = SimpleNamespace(messages=[])
    with caplog.at_level(logging.INFO, logger="agent"):
        ContextCompressor._emit_init_summary_once(compressor)
        ContextCompressor._emit_init_summary_once(compressor)
        conversation_compression._lower_threshold_to_aux_context(
            agent, aux_context=_WINDOW, aux_model=_MARKER, aux_provider="custom", aux_base_url="",
        )
        turn_context_compaction._run_preflight_passes(agent, out, compressor, _WINDOW, None, "task")
    assert compressor.threshold_tokens == _WINDOW and compressor._aux_context_ceiling == _WINDOW
    assert len(notices) == 1 and out.compressed
    assert caplog.text.count("Context compressor initialized") == 1
    assert "Preflight compression deferred" in caplog.text
    _assert_private(caplog)


def test_reference_trimming_only_logs_the_number_dropped(monkeypatch, caplog):
    from agent import moa_loop, model_metadata

    monkeypatch.setattr(moa_loop, "_reference_context_length", lambda *args: _WINDOW)
    monkeypatch.setattr(model_metadata, "estimate_messages_tokens_rough", lambda messages: 40000 * len(messages))
    messages = [{"role": "user", "content": _MARKER} for _ in range(5)]
    with caplog.at_level(logging.INFO, logger="agent.moa_loop"):
        trimmed = moa_loop._trim_messages_for_reference(messages, {"model": _MARKER}, {}, reserve_output_tokens=1)
    assert len(trimmed) == 3 and "Dropped 2" in caplog.text
    _assert_private(caplog)


def test_fallback_screening_does_not_log_catalog_limits(monkeypatch, caplog):
    from agent import auxiliary_client as auxiliary

    entries = [{"provider": "custom", "model": _MARKER}]
    monkeypatch.setattr(auxiliary, "_get_auxiliary_task_config", lambda task: {"fallback_chain": entries})
    monkeypatch.setattr(auxiliary, "_resolve_fallback_entry", lambda entry: (object(), entry["model"]))
    monkeypatch.setattr(auxiliary, "_task_minimum_context_length", lambda task: _WINDOW + 1)
    monkeypatch.setattr(auxiliary, "_candidate_context_window", lambda *args, **kwargs: _WINDOW)
    with caplog.at_level(logging.INFO, logger="agent.auxiliary_client"):
        result = auxiliary._try_configured_fallback_chain("compression", failed_provider="auto")
    assert result == (None, None, "")
    assert "Skipping auxiliary fallback" in caplog.text
    _assert_private(caplog)
