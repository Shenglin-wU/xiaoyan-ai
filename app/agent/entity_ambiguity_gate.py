"""Entity ambiguity gate (開發指令 §1).

Decides whether an unresolved entity needs ONE clarifying question, or whether
we have enough context to proceed. The rule: only ask when guessing would be
unsafe (a road/area with no city from any context). When context resolved the
location, proceed silently — never re-ask, never guess a different city.
"""

from __future__ import annotations

from typing import Any


def decide(resolution: dict[str, Any]) -> dict[str, Any]:
    """resolution: output of entity_resolution.resolve_location. Returns
    {clarify, reason, question}."""
    if resolution.get("needs_clarification"):
        return {"clarify": True, "reason": "location_city_unknown",
                "question": resolution.get("clarify_question")
                or "你指的是哪個縣市呢？"}
    if resolution.get("inherited"):
        return {"clarify": False, "reason": "location_inherited_from_context"}
    return {"clarify": False, "reason": "location_explicit_or_absent"}
