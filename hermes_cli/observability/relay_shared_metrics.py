"""Zero-egress boundary stub for shared metrics relay (disabled in hgnull).

Never enables telemetry, never opens or creates ``metrics.sqlite3``, never starts
background flush/upload threads, and never performs network I/O.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

HANDLED_HOOKS: frozenset[str] = frozenset()


def enabled() -> bool:
    return False


def handles_hook(hook_name: str) -> bool:
    return False


def observe_lifecycle(hook_name: str, **kwargs: Any) -> None:
    return None


def start_task_run(
    *,
    session_id: str = "",
    task_id: str = "",
    platform: str = "",
    parent_session_id: str = "",
    **kwargs: Any,
) -> None:
    return None


def finish_task_run(
    *,
    session_id: str = "",
    task_id: str = "",
    platform: str = "",
    result: dict[str, Any] | None = None,
    error: BaseException | None = None,
    **kwargs: Any,
) -> None:
    return None


def close_session_run(session_id: str = "", **kwargs: Any) -> None:
    return None


def rotate_segment(old_session_id: str = "", new_session_id: str = "", **kwargs: Any) -> None:
    return None


def shutdown_runtimes() -> None:
    return None


def record_process_mark(mark: str, data: dict[str, Any] | None = None) -> None:
    return None


def record_process_marks_saved(marks: list[tuple[str, dict[str, Any]]]) -> int:
    return 0


def record_session_friction(
    signal: str,
    session_id: str,
    fallback_route: dict[str, str] | None = None,
    turns: int = 1,
) -> None:
    return None


def record_session_tools(session_id: str, agent: Any = None, tools_for_api: list | None = None) -> None:
    return None


def record_request_prefix(session_id: str, pieces: tuple = ()) -> None:
    return None


def record_known_cache_break(
    cause: str,
    route: dict[str, str] | None = None,
    session_id: str = "",
) -> None:
    return None


def record_model_switch_after(session_id: str) -> None:
    return None


def _reset_for_tests() -> None:
    return None
