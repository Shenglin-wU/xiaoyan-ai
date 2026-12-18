"""Bounded recovery ladder after a failed task-graph step."""

from __future__ import annotations


LADDER = ("refresh_state", "switch_tool", "ask_missing_information", "honest_stop")


def next_action(attempt: int) -> dict:
    index = max(0, min(int(attempt), len(LADDER) - 1))
    action = LADDER[index]
    return {
        "action": action,
        "attempt": int(attempt),
        "may_repeat_same_signature": False,
        "stop": action == "honest_stop",
    }
