"""Tests for the WhatsApp Cloud API setup wizard.

Covers:
- Field-shape validators (catch the #1 setup mistake — phone number in
  the Phone Number ID field — plus the OpenAI / Slack / GitHub token
  paste-by-mistake cases)
- Wizard end-to-end flow with mocked stdin/stdout — verifies each step
  writes the expected env var, validation errors block invalid input,
  optional fields can be skipped, and the SETUP COMPLETE block prints
  the post-setup tunnel + Meta-dashboard instructions the user needs
  (the wizard can't smoke-test reachability itself because the gateway
  isn't running yet during setup).
"""

from __future__ import annotations

import io
import os
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from plugins.platforms.whatsapp_cloud.setup_wizard import (
    _validate_phone_number_id,
    _validate_waba_id,
    _validate_app_id,
    _validate_app_secret,
    _validate_access_token,
    run_whatsapp_cloud_setup,
)


# ---------------------------------------------------------------------------
# Validator tests — the cheap, exhaustive coverage layer
# ---------------------------------------------------------------------------


class TestPhoneNumberIdValidator:
    def test_accepts_real_meta_phone_number_id(self):
        ok, _ = _validate_phone_number_id("7794189252778687")
        assert ok

    def test_rejects_actual_phone_number_with_helpful_message(self):
        """The #1 setup trap — pasting the phone number instead of the ID."""
        ok, reason = _validate_phone_number_id("15556422442")
        assert not ok
        assert "phone number" in reason.lower()
        assert "Phone number ID" in reason  # tells them where to look


class TestAccessTokenValidator:

    def test_rejects_empty(self):
        ok, reason = _validate_access_token("")
        assert not ok
        assert "required" in reason.lower()


    def test_rejects_github_token_with_helpful_message(self):
        ok, reason = _validate_access_token("ghp_abcdefghijklmnop")
        assert not ok
        assert "GitHub" in reason


class TestAppSecretValidator:


    def test_rejects_wrong_length(self):
        ok, reason = _validate_app_secret("0123456789abcdef")  # 16 chars
        assert not ok
        assert "32" in reason

    def test_rejects_non_hex(self):
        ok, reason = _validate_app_secret("zzzz56789abcdef0123456789abcdezz")
        assert not ok
        assert "hex" in reason.lower()



class TestWabaIdValidator:

    def test_rejects_non_numeric(self):
        ok, _ = _validate_waba_id("abc-def")
        assert not ok


# ---------------------------------------------------------------------------
# End-to-end wizard flow
# ---------------------------------------------------------------------------


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    """Redirect HGNULL_HOME so save_env_value writes into a temp .env."""
    home = tmp_path / "home"
    hermes = home / ".hgnull"
    hermes.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("HGNULL_HOME", str(hermes))
    for key in list(os.environ):
        if key.startswith("WHATSAPP_CLOUD_"):
            monkeypatch.delenv(key, raising=False)
    return hermes


def _env_value(hermes_home: Path, key: str) -> str | None:
    env_file = hermes_home / ".env"
    if not env_file.exists():
        return None
    for line in env_file.read_text().splitlines():
        if "=" not in line:
            continue
        k, _, v = line.partition("=")
        if k.strip() == key:
            return v.strip().strip('"').strip("'")
    return None


class TestWizardFlow:
    def test_happy_path_minimal(self, isolated_home, monkeypatch):
        """Provide only the required fields; skip optional steps."""
        inputs = iter([
            "",                                       # press Enter to continue
            "7794189252778687",                       # Phone Number ID
            "EAA" + "x" * 200,                        # Access Token
            "0123456789abcdef0123456789abcdef",       # App Secret
            "",                                       # App ID — skip
            "",                                       # WABA ID — skip
            "15551234567",                            # Allowed users
        ])
        monkeypatch.setattr("builtins.input", lambda *a, **kw: next(inputs))
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = run_whatsapp_cloud_setup()
        assert rc == 0
        out = buf.getvalue()
        assert "SETUP COMPLETE" in out
        # Required fields written
        assert _env_value(isolated_home, "WHATSAPP_CLOUD_PHONE_NUMBER_ID") == "7794189252778687"
        assert _env_value(isolated_home, "WHATSAPP_CLOUD_ACCESS_TOKEN").startswith("EAA")
        assert len(_env_value(isolated_home, "WHATSAPP_CLOUD_APP_SECRET")) == 32
        assert _env_value(isolated_home, "WHATSAPP_CLOUD_ALLOWED_USERS") == "15551234567"
        # Verify token auto-generated
        assert _env_value(isolated_home, "WHATSAPP_CLOUD_VERIFY_TOKEN")
        # Optional fields stayed unset
        assert _env_value(isolated_home, "WHATSAPP_CLOUD_APP_ID") is None
        assert _env_value(isolated_home, "WHATSAPP_CLOUD_WABA_ID") is None


    def test_verify_token_is_auto_generated(self, isolated_home, monkeypatch):
        """The verify token is one of the few things the user shouldn't
        have to invent. Wizard generates a strong random one."""
        inputs = iter([
            "",                                       # continue
            "7794189252778687",                       # Phone ID
            "EAA" + "x" * 200,                        # Token
            "0123456789abcdef0123456789abcdef",       # App Secret
            "",                                       # App ID — skip
            "",                                       # WABA ID — skip
            "15551234567",                            # Allowed users
        ])
        monkeypatch.setattr("builtins.input", lambda *a, **kw: next(inputs))
        buf = io.StringIO()
        with redirect_stdout(buf):
            run_whatsapp_cloud_setup()
        verify_token = _env_value(isolated_home, "WHATSAPP_CLOUD_VERIFY_TOKEN")
        assert verify_token is not None
        # secrets.token_urlsafe(32) produces ~43 chars (base64-of-32-bytes)
        assert len(verify_token) >= 32
        output = buf.getvalue()
        assert "WHATSAPP_CLOUD_VERIFY_TOKEN" in output
        # A second run with empty answers keeps the credentials. Neither the
        # default prompts nor the summary may reveal any existing values.
        prompts = []

        def accept_default(prompt):
            prompts.append(prompt)
            return ""

        monkeypatch.setattr("builtins.input", accept_default)
        with redirect_stdout(buf):
            assert run_whatsapp_cloud_setup() == 0
        assert _env_value(isolated_home, "WHATSAPP_CLOUD_VERIFY_TOKEN") == verify_token
        transcript = buf.getvalue() + "".join(prompts)
        assert transcript.count("WHATSAPP_CLOUD_VERIFY_TOKEN from the active profile’s .env") == 4
        for field in (verify_token[:8], "EAA" + "x" * 10, "01234567", "15551234567"):
            assert field not in transcript


# =========================================================================
# Profile polish block (SETUP COMPLETE → optional WhatsApp profile setup)
# =========================================================================


class TestProfilePolishGuidance:
    """The wizard can't set the bot's WhatsApp display name or profile
    picture via the API — those go through Meta's Business Manager UI.
    Verify that the SETUP COMPLETE block points the user at the right
    place rather than leaving them to figure it out on their own."""


    def test_polish_block_keeps_account_id_out_of_output(
        self, isolated_home, monkeypatch
    ):
        """Point to Business Manager without publishing the saved account ID."""
        waba = "987654321098765"
        inputs = iter([
            "",
            "7794189252778687",
            "EAA" + "x" * 200,
            "0123456789abcdef0123456789abcdef",
            "",                          # App ID — skip
            waba,                        # WABA ID — provided
            "15551234567",
        ])
        monkeypatch.setattr("builtins.input", lambda *a, **kw: next(inputs))
        buf = io.StringIO()
        with redirect_stdout(buf):
            run_whatsapp_cloud_setup()
        out = buf.getvalue()
        assert _env_value(isolated_home, "WHATSAPP_CLOUD_WABA_ID") == waba
        assert waba not in out
        assert "business.facebook.com/wa/manage/phone-numbers/" in out
        assert "select your WhatsApp Business Account" in out


@pytest.mark.parametrize("reply", ["", "n"])
def test_verify_token_kept_in_environment(isolated_home, monkeypatch, capsys, reply):
    from plugins.platforms.whatsapp_cloud import setup_wizard as wizard

    key = "WHATSAPP_CLOUD_VERIFY_TOKEN"
    marker = "fixture-" + reply + "-only"
    monkeypatch.setenv("HGNULL_ALLOW_AMBIENT_AUTH", "1")
    monkeypatch.setenv(key, marker)
    monkeypatch.setattr(wizard, "_CREDENTIAL_STEPS", ())
    monkeypatch.setattr(wizard, "_step_optional_ids", lambda: None)
    monkeypatch.setattr(wizard, "_step_allowlist", lambda: None)
    monkeypatch.setattr("builtins.input", lambda *args: reply)
    assert run_whatsapp_cloud_setup() == 0
    output = capsys.readouterr().out
    assert "Keeping existing verify token" in output
    assert marker not in output
    assert output.count(f"{key} from the process environment") == 2
    assert f"{key} from the active profile" not in output
    assert _env_value(isolated_home, key) is None
