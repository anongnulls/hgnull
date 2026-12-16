"""Compaction reports identify process-local groups, including resumed sessions."""

import json

import pytest


@pytest.mark.parametrize("per_session", [False, True])
def test_session_count_explains_restart_boundary(monkeypatch, capsys, per_session):
    from agent.compaction_events import compaction_log_record
    from scripts.micro_compaction_report import report

    def telemetry():
        return json.loads(compaction_log_record({"session_id": "private-session", "tokens_delta": -10}, micro=True))

    first = telemetry()
    monkeypatch.setattr("agent.fingerprints._PROCESS_KEY", bytes(32))
    second = telemetry()
    assert first["session_id"] != second["session_id"]
    assert report([first, second], [], per_session=per_session) == 0
    text = capsys.readouterr().out
    assert "process-local" in text and "restart" in text
    assert "private-session" not in text
    assert any("process-local" in line and line.rstrip().endswith("2") for line in text.splitlines())
    if per_session:
        assert first["session_id"] in text and second["session_id"] in text
        assert "process-local session" in text.splitlines()[0]
