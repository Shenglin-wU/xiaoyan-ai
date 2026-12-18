"""Per-turn tool exposure policy for the single Agent loop.

Task understanding decides what the user wants. This module turns that decision
into a narrow tool surface for the current turn so a read-only question cannot
accidentally become a browser or desktop operation. It does not add another
router or execution path; the provider still reasons and plans inside the one
loop with the tools appropriate to the task.
"""

from __future__ import annotations

import re
from typing import Any

from app.agent import task_semantics


# Running code is a real capability and stays available — when it is what was asked
# for. It was reached for as an ESCAPE HATCH instead: a research turn whose web_fetch
# failed tried to write Python to download the page itself, even though the browser had
# already read it, and stopped on the confirmation gate with the content in hand. A tool
# that needs the user's permission is not a retry mechanism, so it is withheld unless
# the request actually asks for code.
_CODE_TOOLS = frozenset({"run_python"})
# Our own search, on a turn where the user named who should answer. Running it
# alongside the browser work is how 「幫我用 GPT 問台灣房市」 spent a long time driving
# ChatGPT and then answered from a search anyway. They chose the source; if we
# cannot reach it, the honest outcome is saying where it stuck, not a substitute
# handed over as though it were what they asked for.
_OUR_OWN_SEARCH = frozenset({"web_search", "web_fetch"})
def asks_for_code(understanding: dict[str, Any] | None) -> bool:
    """Did the user ask for code to be written or run, in their own words?"""
    from app.agent import task_complexity

    return task_complexity.asks_for_code(
        str((understanding or {}).get("original_text") or ""))


_READ_ONLY_RESEARCH_TOOLS = frozenset({
    "web_search",
    "web_fetch",
    "data_analyze",
})


def _denied_for(understanding: dict[str, Any] | None) -> set[str]:
    """Tools withheld from an otherwise unrestricted turn."""
    u = understanding or {}
    denied = set() if asks_for_code(u) else set(_CODE_TOOLS)
    text = str(u.get("original_text") or u.get("normalized_request") or "")
    if task_semantics.names_a_service(text):
        denied |= _OUR_OWN_SEARCH
    return denied


def _asks_for_a_visible_operation(u: dict[str, Any]) -> bool:
    """The same sentence also asks to open a named site or program (「自己打開…Facebook…看
    建立粉絲專頁的表單…幫我準備…方案」): 方案 made it advice, and the turn lost every tool
    it needed to open anything (2026-12-04, phase 1 of 小言's own Page)."""
    text = str(u.get("original_text") or "")
    if not text:
        return False
    from app.agent import goal_normalizer, target_resolver

    if not goal_normalizer.asks_to_open(text):
        return False
    t = target_resolver.resolve(text)
    return bool(t.get("open_target_first")) or t.get("target_type") in ("web_app", "local_app")


def decide(understanding: dict[str, Any] | None) -> dict[str, Any]:
    """Return the tool policy for one understood turn.

    Read-only reasoning requests are informational unless the user separately
    asks for a visible operation. Search results may be evidence, but browser,
    desktop, file-write and external-action tools are intentionally unavailable.
    Pure conversation receives no tools.
    """
    u = understanding or {}
    if task_semantics.is_read_only_reasoning(u) and not _asks_for_a_visible_operation(u):
        return {
            "mode": "read_only_research",
            "allowed_tools": sorted(_READ_ONLY_RESEARCH_TOOLS),
            "reason": "read_only_reasoning_requires_analysis_not_computer_operation",
        }
    if task_semantics.is_pure_conversation(u):
        return {
            "mode": "conversation_only",
            "allowed_tools": [],
            "reason": "conversation_does_not_require_computer_operation",
        }
    return {
        "mode": "unrestricted",
        "allowed_tools": None,
        "denied_tools": sorted(_denied_for(u)),
        "reason": "task_may_require_general_tools",
    }


def filter_schemas(schemas: list[dict], policy: dict[str, Any] | None) -> list[dict]:
    """Filter already contract-approved schemas for this turn."""
    allowed = (policy or {}).get("allowed_tools")
    denied = set((policy or {}).get("denied_tools") or ())
    kept = list(schemas) if allowed is None else [
        schema for schema in schemas if schema.get("name") in set(allowed)]
    return [schema for schema in kept if schema.get("name") not in denied]


def with_skill_tools(policy: dict[str, Any], message: str,
                     understanding: dict[str, Any] | None = None) -> dict[str, Any]:
    """Make sure a selected skill's declared tools are actually available.

    Every installed skill declares allowed_tools — the research brief names
    web_search/web_fetch/data_analyze, the web operator names the browser set — and
    nothing read it. The field was validated on install and then ignored, so a skill
    could be selected for a turn whose policy had already removed the tools it exists
    to use, and it would have to talk about the job instead of doing it. That failure
    shape has cost this product a lot this week.

    Widening only, never narrowing: a skill saying what it needs is a statement about
    itself, not permission to reach past the turn's own limits. Withheld tools stay
    withheld — code execution is opt-in and a skill cannot opt in on the user's behalf.
    """
    allowed = (policy or {}).get("allowed_tools")
    if allowed is None:          # already unrestricted
        return policy
    try:
        from app.skills import runtime as skill_runtime

        wanted: set[str] = set()
        for skill in skill_runtime.select_for_task(message, understanding, limit=2):
            if skill.get("installed"):
                wanted |= {str(t) for t in (skill.get("allowed_tools") or [])}
    except Exception:  # noqa: BLE001 - a hint must never break the turn
        return policy
    denied = set((policy or {}).get("denied_tools") or ())
    wanted -= denied
    if not wanted:
        return policy
    return {**policy, "allowed_tools": sorted(set(allowed) | wanted),
            "reason": str(policy.get("reason") or "") + "+skill_declared_tools"}
