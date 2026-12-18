"""Strategy Planner (開發指令 §5) — outcome-driven strategy selection + fallbacks.

When a task can be done several ways, 小言 should not commit to one method and
give up when it's blocked. This module produces a primary strategy plus an
ordered list of fallbacks and a switch budget, so that when the current strategy
is exhausted (e.g. a browser form is blocked) the agent switches channel
(official API / web read / another official entry / a reliable secondary source)
instead of asking the user to repeat themselves.

It composes channel_selector (the channel ranking) — it does NOT duplicate it —
and adds the switch-tracking structure. It is a HINT injected into the loop; the
LLM stays the decision maker. No per-site logic.
"""

from __future__ import annotations

from typing import Any

from app.agent import channel_selector as cs
from app.agent import task_semantics

# Generic strategy ladder (§5), most-reliable first. These are strategy NAMES
# (how to get the result), distinct from channel_selector's channel ids.
OFFICIAL_STRUCTURED = "official_structured_data"
WEB_READ = "web_read"
STRUCTURED_PAGE = "structured_data_page"
BROWSER_FORM = "browser_form"
ALT_OFFICIAL = "alternative_official_source"
SECONDARY_SOURCE = "reliable_secondary_source"
DESKTOP_UI = "desktop_ui"
LOCAL_DATA = "local_data"
VISION = "vision"
COORDINATES = "coordinates"
CONVERSATION = "conversation_only"

MAX_STRATEGY_SWITCHES = 3

# channel_selector channel id -> strategy name
_CHANNEL_TO_STRATEGY = {
    cs.LOCAL_API: LOCAL_DATA,
    cs.OFFICIAL_API: OFFICIAL_STRUCTURED,
    cs.WEB_RESEARCH: WEB_READ,
    cs.BROWSER_DOM: BROWSER_FORM,
    cs.DESKTOP_UIA: DESKTOP_UI,
    cs.VISION: VISION,
    cs.COORDINATES: COORDINATES,
}

# A data-research/analysis task gets the official-first research ladder (§5 example).
_RESEARCH_PLAN = [OFFICIAL_STRUCTURED, WEB_READ, BROWSER_FORM, ALT_OFFICIAL, SECONDARY_SOURCE]

_RESEARCH_INTENTS = {"research", "research_and_analyze", "lookup", "compare", "find_places"}


def _is_research(understanding: dict[str, Any]) -> bool:
    u = understanding or {}
    intent = (u.get("intent") or "").lower()
    if any(k in intent for k in ("research", "analyz", "lookup", "compare", "查", "find_place")):
        return True
    if intent in _RESEARCH_INTENTS:
        return True
    if u.get("requested_outputs") or (u.get("entities") or {}).get("data_type"):
        return True
    return False


def plan(understanding: dict[str, Any]) -> dict[str, Any]:
    """Return {primary_strategy, fallback_strategies, current_attempt,
    max_strategy_switches, channel_ladder}. A hint, not a controller."""
    if task_semantics.is_pure_conversation(understanding):
        strategies = [CONVERSATION]
    elif task_semantics.is_read_only_reasoning(understanding):
        strategies = _strategies_from_channels(understanding)
    elif _is_research(understanding):
        strategies = list(_RESEARCH_PLAN)
    else:
        strategies = _strategies_from_channels(understanding)
        if not strategies:
            strategies = [WEB_READ, BROWSER_FORM]
    # What happened last time this approach was used for this kind of task. The
    # store recorded outcomes and nothing read them back, so an approach that timed
    # out yesterday was still chosen first today. Ties keep their order, so with no
    # experience the ladder is exactly what it was.
    strategies = _remembered_order(understanding, strategies)
    primary, fallbacks = strategies[0], strategies[1:]
    return {
        "primary_strategy": primary,
        "fallback_strategies": fallbacks,
        "current_attempt": 1,
        "max_strategy_switches": min(MAX_STRATEGY_SWITCHES, len(fallbacks)),
        "channel_ladder": strategies,
        "principle": "目前策略受阻時，先在本機嘗試替代通道（官方 API、Web Read、"
                     "另一個官方入口、可靠次要來源），不要直接要求使用者重說。",
    }


def _remembered_order(understanding: dict[str, Any], strategies: list[str]) -> list[str]:
    """Reorder by what has worked before. Never raises: learning cannot block a plan."""
    try:
        from app.agent import experience_memory as memory

        task = str((understanding or {}).get("intent") or "?")
        situation = memory.strategy_situation("-", task)
        return memory.advise(situation, strategies, action_of=memory.strategy_action)
    except Exception:  # noqa: BLE001
        return strategies


def _strategies_from_channels(understanding: dict[str, Any]) -> list[str]:
    strategies: list[str] = []
    for ranked in cs.select(understanding)["ranked"]:
        strategy = _CHANNEL_TO_STRATEGY.get(ranked["channel"])
        if strategy and strategy not in strategies:
            strategies.append(strategy)
    return strategies


def next_strategy(plan_state: dict[str, Any], switches_done: int) -> str | None:
    """The next strategy to try after `switches_done` switches, or None if the
    switch budget is spent or there are no more fallbacks."""
    fallbacks = plan_state.get("fallback_strategies", [])
    if switches_done >= plan_state.get("max_strategy_switches", 0):
        return None
    if switches_done < len(fallbacks):
        return fallbacks[switches_done]
    return None


def exhausted(plan_state: dict[str, Any], switches_done: int) -> bool:
    return next_strategy(plan_state, switches_done) is None
