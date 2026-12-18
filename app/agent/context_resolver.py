"""Context resolver (開發指令 §1).

Builds the resolved context for a turn: pulls the most recent explicit address
out of the dialogue history and the carried Task-State entities, and hands them
to entity_resolution so an elliptical follow-up keeps the prior location.
Composed by understanding; not a second understanding entry point.
"""

from __future__ import annotations

from typing import Any, Optional

from app.agent import entity_resolution

_ADDR_KEYS = ("city", "district", "road", "section", "lane", "alley", "number")


def recent_address(history: Optional[list]) -> dict:
    """The most recent explicit address mentioned by the user in the dialogue."""
    from app.agent.understanding import extract_address

    for msg in reversed(history or []):
        if msg.get("role") != "user":
            continue
        addr = extract_address(msg.get("content", "") or "")
        if addr.get("city") or addr.get("road") or addr.get("district"):
            return {k: v for k, v in addr.items() if k in _ADDR_KEYS}
    return {}


def resolve_entities(current_entities: dict, context: dict) -> dict[str, Any]:
    """Resolve the operative location for this turn from all context sources."""
    context = context or {}
    task_entities = {k: v for k, v in (context.get("task_entities") or {}).items()
                     if k in _ADDR_KEYS}
    hist_addr = recent_address(context.get("history"))
    res = entity_resolution.resolve_location(
        {k: v for k, v in (current_entities or {}).items() if k in _ADDR_KEYS},
        task_entities=task_entities,
        recent_address=hist_addr,
        user_default_region=context.get("user_default_region"),
        page_region=context.get("page_region"),
    )
    return res
