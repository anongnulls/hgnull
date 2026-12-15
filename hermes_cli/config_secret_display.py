"""Masking of credential-shaped config values before ``hgnull config`` prints them (moved out of
``hermes_cli.config``, which re-exports ``redact_config_value`` for its callers)."""

from __future__ import annotations

from typing import Any


def redact_config_value(value: Any, _depth: int = 0, *, key: str = "") -> Any:
    """Mask a whole credential field before walking any nested settings.

    An unresolved environment reference names the variable, not its contents.
    A YAML number can be a password. Boolean feature switches are safe.
    """
    from hermes_cli.config import _ENV_PLACEHOLDER_RE, _is_secret_config_key

    if _depth > 20:
        return "[redacted]"
    if key and _is_secret_config_key(key) and value is not None and not isinstance(value, bool):
        if not (isinstance(value, str) and _ENV_PLACEHOLDER_RE.fullmatch(value)):
            return "[redacted]"
    if isinstance(value, dict):
        return {
            k: redact_config_value(v, _depth + 1, key=k if isinstance(k, str) else "")
            for k, v in value.items()}
    if isinstance(value, list):
        return [redact_config_value(v, _depth + 1) for v in value]
    return value
