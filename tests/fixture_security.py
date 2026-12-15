"""Small checks shared by fixtures that handle synthetic accounts and loopback HTTP."""
from __future__ import annotations

import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit
from uuid import UUID


def https_host(url: str, host: str) -> bool:
    """Compare the parsed authority, never a hostname prefix in a path or username."""
    try:
        parts = urlsplit(str(url))
        return (parts.scheme == "https" and parts.hostname == host
                and parts.username is None and parts.port in (None, 443))
    except ValueError:
        return False


def mentions_host(text: str, expected: str) -> bool:
    """Match a displayed hostname or URL token in prose, not a fragment of another domain."""
    return re.search(r"(?<![\w.-])" + re.escape(expected) + r"(?![\w@-]|\.\w)", text) is not None


def write_fixture(path: Path | str, text: str) -> None:
    """Publish synthetic state atomically with owner-only access, without following a final link."""
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(text.encode("utf-8"))
            stream.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def owner_fixture_request(frame: dict, session: str, text: str) -> dict:
    """Accept only the two RPCs the local prompt-forwarding fixtures expect."""
    if not isinstance(frame, dict) or type(frame.get("id")) is not int:
        raise ValueError("invalid fixture request")
    expected = {"jsonrpc": "2.0", "id": int(frame["id"])}
    if frame.get("method") == "session.resume":
        expected.update(method="session.resume", params={"session_id": session, "omit_messages": True})
    elif frame.get("method") == "prompt.submit":
        params = frame.get("params")
        submission = params.get("submission_id") if isinstance(params, dict) else None
        if not isinstance(submission, str) or not re.fullmatch(r"desktop-forward-[0-9a-f]{32}", submission):
            raise ValueError("invalid submission id")
        request_id = "desktop-forward-" + UUID(submission.removeprefix("desktop-forward-")).hex
        expected.update(method="prompt.submit", params={"session_id": session, "text": text,
                                                        "submission_id": request_id})
    else:
        raise ValueError("unexpected fixture method")
    if frame != expected:
        raise ValueError("unexpected fixture request")
    return expected
