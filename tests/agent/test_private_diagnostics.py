"""Loggers must not receive opaque runtime values, including in deferred formatting arguments."""

import json
import logging

import httpx
import pytest


_MARKER = "opaque-fixture-marker"


def _assert_private(caplog):
    assert caplog.records
    for record in caplog.records:
        assert _MARKER not in record.getMessage()
        assert _MARKER not in repr(record.args)
        assert not record.exc_info


def test_private_compaction_fields_still_group_related_records(caplog):
    from agent import compaction_events
    from agent.conversation_compression_telemetry import _log_attempt_record

    payload = {
        "event": _MARKER, "session_id": _MARKER, "attempt_id": _MARKER,
        "main_model": _MARKER, "aux_provider": _MARKER,
        "tokens_before": _MARKER, "tokens_after": 213, "fallback_used": _MARKER,
        "trigger_source": _MARKER, "method": "none", "failure_class": "exception:" + _MARKER,
        "unexpected_field": _MARKER, "occupancy_pct": float("nan"),
    }
    with caplog.at_level(logging.INFO, logger="agent.conversation_compression"):
        _log_attempt_record(payload)
    _assert_private(caplog)
    batch = json.loads(caplog.records[-1].args[0])

    micro = json.loads(compaction_events.compaction_log_record(payload, micro=True))
    assert batch["event"] == "compression_attempt" and micro["event"] == "micro_compaction"
    assert batch["session_id"] == micro["session_id"]
    assert len(batch["session_id"]) == 24
    assert batch["attempt_id"] != batch["session_id"]
    assert batch["occupancy_pct"] is None
    assert batch["session_id"] != json.loads(compaction_events.compaction_log_record({"session_id": "different"}))["session_id"]
    assert batch["failure_class"] == "exception" and batch["trigger_source"] == "other"
    assert batch["tokens_after"] == 213 and batch["method"] == "none"
    assert batch["fallback_used"] is None and batch["tokens_before"] is None
    assert "unexpected_field" not in batch and _MARKER not in json.dumps(micro)
    assert payload["session_id"] == _MARKER


@pytest.mark.parametrize("code", [99, 100, 401, 599, 600, _MARKER, True])
def test_usage_fetch_logs_only_a_valid_http_status(caplog, monkeypatch, code):
    from agent import account_usage

    request = httpx.Request("GET", "https://example.invalid/" + _MARKER)
    response = httpx.Response(401, request=request)
    response.status_code = code
    error = httpx.HTTPStatusError(_MARKER, request=request, response=response)

    def rejected(_base_url, _api_key):
        raise error

    monkeypatch.setitem(account_usage._USAGE_FETCHERS, _MARKER, rejected)
    errors = []
    assert account_usage.fetch_account_usage(_MARKER, on_error=errors.append) is None
    assert errors == [error]
    _assert_private(caplog)
    assert _MARKER not in account_usage.describe_fetch_error(error)
    assert "HTTPStatusError" in caplog.text
    if type(code) is int and 100 <= code <= 599:
        assert f"HTTP {code}" in caplog.text
    else:
        assert "HTTP " not in caplog.text


def test_secret_source_names_do_not_reach_logs(monkeypatch, caplog):
    from agent.secret_sources import registry

    monkeypatch.setattr(registry, "list_sources", lambda **kwargs: [])
    assert not registry._ordered_enabled_sources({"sources": [_MARKER]})
    _assert_private(caplog)
    assert "1 unknown sources" in caplog.text


def test_rejected_cross_profile_access_does_not_log_profile_data(caplog):
    from agent.memory_caller_scope import _refuse

    _refuse(_MARKER, _MARKER, True)
    _assert_private(caplog)
    assert "multiplexed=True" in caplog.text
    assert "reason=unknown" in caplog.text


def test_endpoint_normalization_retains_path_only_in_the_result(caplog):
    from agent.auxiliary_openai_url import _to_openai_base_url

    url = f"https://api.z.ai/{_MARKER}/anthropic"
    with caplog.at_level(logging.DEBUG, logger="agent.auxiliary_client"):
        assert _to_openai_base_url(url) == f"https://api.z.ai/{_MARKER}/coding/paas/v4"
        custom = f"https://{_MARKER}.example.invalid/anthropic"
        assert _to_openai_base_url(custom) == custom
    _assert_private(caplog)


def test_unhealthy_route_uses_closed_labels_for_mark_and_skip(caplog, monkeypatch):
    from agent import auxiliary_client

    for key in ("_aux_unhealthy_until", "_aux_unhealthy_reason", "_aux_unhealthy_logged_at"):
        monkeypatch.setattr(auxiliary_client, key, {})
    with caplog.at_level(logging.INFO, logger="agent.auxiliary_client"):
        auxiliary_client._mark_provider_unhealthy(_MARKER, ttl=60, reason=_MARKER, model=_MARKER)
        auxiliary_client._log_skip_unhealthy(_MARKER, _MARKER, model=_MARKER)
    _assert_private(caplog)
    assert "marking provider unhealthy" in caplog.text
    assert "skipping provider" in caplog.text
    assert "payment" not in caplog.text
