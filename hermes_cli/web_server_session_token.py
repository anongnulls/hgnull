"""The dashboard session token: where its value comes from.

The desktop shell mints the token via HGNULL_DASHBOARD_SESSION_TOKEN; a
"file:<path>" value instead names a file to read it from. With no variable, a
fresh 64-byte random token is minted per server start. It dies with the process
and never appears in a served page: a browser receives it through a one-use
launch link exchanged for an HttpOnly SameSite=Strict cookie.
"""

import os
import secrets
from pathlib import Path


def resolve_session_token() -> str:
    env_var = "HGNULL_DASHBOARD_SESSION_TOKEN"
    env_token = os.environ.get(env_var)
    if not env_token:
        return secrets.token_urlsafe(64)
    # A "file:" prefix means the value is a token-file path, not a token:
    # deployment managers hand a secret over as a file, and a path -- unlike
    # the token -- can sit in a service Environment= without exposing secrets.
    if env_token.startswith("file:"):
        token_file = env_token[len("file:") :]
        try:
            token = Path(token_file).read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeError) as exc:
            raise SystemExit(
                f"{env_var} names an unreadable token file ({token_file}): {exc}"
            ) from exc
        if not token:
            raise SystemExit(
                f"{env_var} names an empty token file ({token_file})"
            )
        return token
    return env_token
