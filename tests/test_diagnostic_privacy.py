"""Regression checks for CLI and mailbox output using synthetic values only."""
import errno
import logging


def test_unusable_mailbox_omits_profile_path(tmp_path, caplog):
    from bots import live_delivery

    path = tmp_path / "private-mailbox-marker"
    with caplog.at_level(logging.WARNING):
        refusal = live_delivery._unusable(path, PermissionError(errno.EACCES, "denied"))
    assert refusal.errno == errno.EACCES
    assert "private-mailbox-marker" not in caplog.text
    assert "bot_live_delivery" in caplog.text


def test_prompt_redacts_before_reading_without_logging_command(monkeypatch, capsys):
    from approval import prompt

    captured = []
    monkeypatch.setattr(prompt, "_read_choice", lambda text, timeout: captured.append(text) or "deny")
    monkeypatch.setattr("prompt_toolkit.application.current.get_app_or_none", lambda: None)
    assert prompt.prompt_dangerous_approval(
        "echo review-marker", "verify action", title="Confirm this operation?"
    ) == "deny"
    assert "review-marker" in captured[0]
    assert "Confirm this operation?" in captured[0]
    assert "review-marker" not in capsys.readouterr().out


def test_callback_failure_does_not_log_error_body(caplog):
    from approval import prompt

    def refuse(*args, **kwargs):
        raise RuntimeError("private-failure-marker")

    with caplog.at_level(logging.ERROR):
        result = prompt.prompt_dangerous_approval("test", "check", approval_callback=refuse)
    assert result == "cancelled"
    assert "private-failure-marker" not in caplog.text
    assert "RuntimeError" in caplog.text


def test_discontinued_login_uses_current_profile_model_picker(monkeypatch):
    from agent.turn_failure_copy import discontinued_login_remedy, oauth_relogin_command

    monkeypatch.setattr("hermes_constants.profile_cli_selector", lambda: "-p sample ")
    picker = oauth_relogin_command("qwen-oauth")
    assert picker == "hgnull -p sample model"
    assert f"`{picker}`" in discontinued_login_remedy("QWEN-OAUTH")
