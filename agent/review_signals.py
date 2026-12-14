"""Expose the skill and memory cadence to ``post_llm_call`` hooks.

Counters remain available to plugins. Reaching a cadence never starts a built-in model
review. Users request a review with /refine.
"""

from __future__ import annotations

from typing import Any, NoReturn


def _read_only(*_args: Any, **_kwargs: Any) -> NoReturn:
    raise TypeError("review_signals is read-only")


class ReviewSignals(dict):
    """A read-only ``dict``: one instance reaches every ``post_llm_call`` callback, so no plugin may
    change what the next one reads. Plain ``dict`` on the wire (plugin host) and through copy/pickle."""

    __setitem__ = __delitem__ = __ior__ = _read_only  # type: ignore[assignment]
    clear = pop = popitem = setdefault = update = _read_only  # type: ignore[assignment]

    def __reduce__(self):
        return (ReviewSignals, (dict(self),))


def skill_review_due(agent: Any) -> bool:
    """The skill-review trigger: enough tool-calling iterations since the last skill review (or
    ``skill_manage`` call) and the agent can manage skills at all."""
    return (
        agent._skill_nudge_interval > 0
        and agent._iters_since_skill >= agent._skill_nudge_interval
        and "skill_manage" in agent.valid_tool_names
    )


def build_review_signals(agent: Any, *, memory_review_due: bool, skill_review_due: bool) -> ReviewSignals:
    """``post_llm_call``'s ``review_signals`` for the turn ``agent`` is finalizing; counters are the
    values at hook time (a due skill review resets its counter only after the hook)."""
    return ReviewSignals(
        tool_iterations_since_skill_review=int(agent._iters_since_skill),
        user_turns_since_memory_review=int(agent._turns_since_memory),
        skill_review_due=bool(skill_review_due),
        memory_review_due=bool(memory_review_due),
        background_review_enabled=False,
        skill_nudge_interval=int(agent._skill_nudge_interval),
        memory_nudge_interval=int(agent._memory_nudge_interval),
    )
