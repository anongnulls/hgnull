"""Zero-egress local-only auth stub for vendored browser-harness-gnull.

Remote cloud browser OAuth, device login, and API key exchange are disabled.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import paths

DEFAULT_CLIENT_ID = "disabled"
CALLBACK_PATH = ""
AUTH_TIMEOUT_SECONDS = 0


class CloudAuthRequired(RuntimeError):
    """Raised when a cloud-only browser endpoint is requested in local-only mode."""


class AuthError(RuntimeError):
    """Raised when cloud auth is invoked in local-only mode."""


@dataclass
class PendingCallback:
    code: str | None = None
    error: str | None = None


@dataclass
class BrowserAuthStart:
    url: str = ""
    verifier: str = ""


@dataclass
class DeviceAuthStart:
    device_code: str = ""
    user_code: str = ""
    verification_uri: str = ""


@dataclass
class AuthRecord:
    api_key: str = ""


def auth_base() -> str:
    return ""


def client_id() -> str:
    return DEFAULT_CLIENT_ID


def auth_path() -> Path:
    return paths.config_dir() / "auth.json"


def load_auth_file(path: Path | None = None) -> dict:
    return {}


def save_auth_record(record: AuthRecord, path: Path | None = None) -> None:
    raise AuthError("Cloud browser auth is disabled.")


def clear_auth(path: Path | None = None) -> bool:
    return False


def stored_auth_record(path: Path | None = None) -> dict | None:
    return None


def get_browser_use_api_key() -> str:
    return ""


def auth_status() -> dict:
    return {"authenticated": False, "source": "disabled", "reason": "local-only"}


def start_browser_auth(*args, **kwargs) -> BrowserAuthStart:
    raise AuthError("Cloud browser auth is disabled.")


def complete_browser_auth(*args, **kwargs) -> AuthRecord:
    raise AuthError("Cloud browser auth is disabled.")


def browser_login(*args, **kwargs) -> AuthRecord:
    raise AuthError("Cloud browser auth is disabled.")


def start_device_auth(*args, **kwargs) -> DeviceAuthStart:
    raise AuthError("Cloud browser auth is disabled.")


def complete_device_auth(*args, **kwargs) -> AuthRecord:
    raise AuthError("Cloud browser auth is disabled.")


def device_login(*args, **kwargs) -> AuthRecord:
    raise AuthError("Cloud browser auth is disabled.")


def api_key_stdin_login(*args, **kwargs) -> AuthRecord:
    raise AuthError("Cloud browser auth is disabled.")


def run_auth_cli(argv: list[str]) -> int:
    print("Cloud browser auth is permanently disabled.")
    return 0 if argv == ["status"] else 1
