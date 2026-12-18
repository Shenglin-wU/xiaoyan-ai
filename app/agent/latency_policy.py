"""Central latency budgets for the single agent execution path.

These budgets bound waiting; they never bypass safety, confirmation, tool
verification, or the one-router/one-loop architecture.
"""

from __future__ import annotations

DETERMINISTIC_PLANNING_TIMEOUT_S = 10.0
# Every turn that reaches the loop is real work: greetings, capability questions and
# contentless requests are all answered by local routes first, and `understanding`
# labels the rest `chat_or_unknown`. So there is no conversational tier here — an
# 8-second tier existed, was unreachable, and its value was applied by fall-through
# to work that needed longer: 「幫我寫一份社區停電通知草稿」 and 「列出重點、做成一份
# 文件，還要一個簡報大綱」 both died at ~8.1s with 「想太久」, a self-inflicted failure
# on work the agent could do (the slide request now finishes in ~19s).
DEFAULT_TIMEOUT_S = 20.0
RESEARCH_TIMEOUT_S = 30.0
# A task the classifier POSITIVELY called multi-step is doing several things in
# one turn - research, then a table, then a draft. 「幫我查…整理成表格…再寫
# 一篇貼文草稿」 spent its whole 20-second default inside the first model call
# and returned nothing at all. This policy's own rule: a deadline shorter than
# the work is a failure we cause rather than one we report.
MULTI_STEP_TIMEOUT_S = 60.0
# The deadline was set by the task and not by who answers it. 「幫我把下載資料夾的照片
# 按月份整理好」 went to gemini-3.1-pro, whose one reply took 16.6s on a good run, under
# a 20-second budget sized for flash - and timed out on the next run. A turn the
# selector gives to the reasoning model gets a deadline that model can meet.
REASONING_MODEL_TIMEOUT_S = 45.0
# A deliverable is written INSIDE one tool call (a film's scenes, a document, a deck),
# and a function call arrives whole: nothing streams while the model writes it. A
# 2-minute film's script (24 scenes, narration and picture prompts) took longer than
# the 20-second silence allowed, and the person was told 「我這次想太久」 after the
# film tool had asked for a longer script (2026-10-27).
LONG_WRITING_TIMEOUT_S = 75.0

_LONG_WRITING_INTENTS = {"edit_video", "compose_document", "creative_generation"}

_RESEARCH_INTENTS = {
    "research",
    "research_only",
    "research_and_draft",
    "research_and_draft_for_review",
    "research_write_and_publish",
    "read_webpage",
}

_DETERMINISTIC_PLANNING_INTENTS = {
    "open_app",
    "open_result",
    "play_media",
    "youtube_play",
    "weather",
    "time",
    "screenshot",
    "product_update",
}


def _positively_identified(complexity: dict) -> bool:
    """Did the classifier RECOGNISE multi-step work, or merely fail to recognise
    anything? A fall-through reason means the latter and earns no extra budget."""
    from app.agent import fallthrough

    return str(complexity.get("reason") or "") not in fallthrough.SENTINELS


def provider_timeout_s(task_profile: dict | None, *, model_tier: str = "") -> float:
    """The provider deadline for one model turn: the task's budget, raised for the
    reasoning model, which is slower by design."""
    base = _task_timeout_s(task_profile)
    if model_tier == "reasoning":
        return max(base, REASONING_MODEL_TIMEOUT_S)
    return base


def _task_timeout_s(task_profile: dict | None) -> float:
    """Return the provider deadline for one model turn.

    Clear tasks should normally be handled before the loop.  The 10-second tier
    is a guard for a deterministic-looking command that still reaches planning,
    while genuine research retains the longer 30-second evidence budget.  Anything
    not positively identified gets the default budget, because a deadline shorter
    than the work is a failure we cause rather than one we report.
    """
    profile = task_profile or {}
    intent = str(profile.get("intent") or "").strip().lower()
    freshness = profile.get("freshness") or {}
    complexity = profile.get("task_complexity") or {}
    if str(complexity.get("intent") or "") == "bounded_multi_step" \
            and _positively_identified(complexity):
        return MULTI_STEP_TIMEOUT_S
    if intent in _LONG_WRITING_INTENTS:
        return LONG_WRITING_TIMEOUT_S
    if intent in _RESEARCH_INTENTS or str(freshness.get("tier") or "").upper() == "A":
        return RESEARCH_TIMEOUT_S
    if intent in _DETERMINISTIC_PLANNING_INTENTS:
        return DETERMINISTIC_PLANNING_TIMEOUT_S
    return DEFAULT_TIMEOUT_S
