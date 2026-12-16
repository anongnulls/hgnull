"""Connector diagnostics must never serialize untrusted inputs or exception bodies."""

import logging
from unittest.mock import Mock

import pytest


def test_signed_image_cache_failure_keeps_url_out_of_logs(caplog, monkeypatch):
    from plugins.image_gen import _common

    signed_url = "https://images.example.test/art?sig=private-field"
    monkeypatch.setattr(_common, "save_url_image", Mock(side_effect=TimeoutError(signed_url)))
    with caplog.at_level(logging.WARNING):
        assert _common.cache_url_best_effort(signed_url, prefix="img", label="test") == signed_url
    assert "TimeoutError" in caplog.text
    assert "private-field" not in caplog.text


@pytest.mark.parametrize("error", [None, FileExistsError(), OSError("private-field")])
def test_matrix_recovery_does_not_log_output_path_or_error(error, monkeypatch, caplog):
    from plugins.platforms.matrix import adapter

    writer = Mock(return_value="private-field/path", side_effect=error)
    monkeypatch.setattr(adapter, "_write_matrix_recovery_key_output_file", writer)
    with caplog.at_level(logging.WARNING):
        adapter._handle_generated_matrix_recovery_key("private-field/recovery")
    writer.assert_called_once_with("private-field/recovery")
    assert "MATRIX_RECOVERY_KEY" in caplog.text
    assert "private-field" not in caplog.text
