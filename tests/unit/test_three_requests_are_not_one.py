"""A three-part request collapsed into its last part.

「幫我查楊梅區三個主要社區的行情，整理成表格，再幫我寫一篇貼文草稿」 was answered in
seven seconds with 「草稿已經整理好了」 and zero tool calls: no research, no table, and
numbers that came from the model rather than from any source. The draft fast path had
claimed the turn.

task_complexity had already assigned it to the agent loop with the POSITIVE reason
bounded_deliverable. Only a fall-through reason — nothing recognised — may leave a
single-deliverable fast path in charge; that distinction is the whole point of
fallthrough.SENTINELS.

With the turn in the loop it does all three: web_search + web_fetch + create_spreadsheet,
all verified, a real .xlsx artifact, and a draft built on the figures it looked up.
"""
from __future__ import annotations

from app.agent import fallthrough, latency_policy, task_complexity

MULTI = "幫我查楊梅區三個主要社區的行情，整理成表格，再幫我寫一篇貼文草稿"
PLAIN = "幫我寫一篇楊梅中正路大樓的Facebook貼文，先給我看不要發"


def test_the_classifier_recognises_the_multi_part_request():
    decision = task_complexity.classify(MULTI)
    assert decision.owner == "agent_loop"
    assert decision.reason == "bounded_deliverable"
    assert fallthrough.reason_unresolved(decision) is False


def test_a_draft_then_publish_workflow_keeps_the_fast_path():
    """「幫我在FB發文 關於父親節 先打草稿給我看 我說OK在幫我發文」 is one deliverable now,
    with publishing gated on the user's approval — not three things at once."""
    decision = task_complexity.classify(
        "幫我在FB發文 關於父親節 先打草稿給我看 我說OK在幫我發文")
    assert decision.intent == "cross_app_workflow"


def test_a_plain_draft_is_only_a_fall_through():
    """It must keep its fast path: the classifier did not recognise anything here,
    and a fall-through may never be read as a positive finding."""
    decision = task_complexity.classify(PLAIN)
    assert fallthrough.reason_unresolved(decision) is True


def test_the_fast_draft_path_yields_only_on_a_positive_finding():
    from pathlib import Path

    source = Path("app/agent/router.py").read_text(encoding="utf-8")
    start = source.index("def _resolve_fast_draft_preview")
    body = source[start:start + 3000]
    assert "fallthrough.reason_unresolved(decision)" in body
    # Narrow on purpose: several deliverables asked for NOW, not a workflow whose
    # later step is gated on the user (先打草稿給我看，我說 OK 再發).
    assert 'decision.intent == "bounded_multi_step"' in body


def test_a_recognised_multi_step_task_gets_time_to_do_it():
    # The default 20 seconds was spent inside the first model call and the turn
    # returned nothing at all.
    positive = {"task_complexity": {"intent": "bounded_multi_step",
                                    "reason": "bounded_deliverable"}}
    assert latency_policy.provider_timeout_s(positive) == latency_policy.MULTI_STEP_TIMEOUT_S
    assert latency_policy.MULTI_STEP_TIMEOUT_S > latency_policy.RESEARCH_TIMEOUT_S


def test_extra_time_is_not_granted_on_a_fall_through():
    for reason in fallthrough.SENTINELS:
        profile = {"task_complexity": {"intent": "bounded_multi_step", "reason": reason}}
        assert latency_policy.provider_timeout_s(profile) == latency_policy.DEFAULT_TIMEOUT_S


def test_the_extra_budget_fits_inside_the_turn_ceiling():
    from app.agent import loop

    assert latency_policy.MULTI_STEP_TIMEOUT_S < loop.PROVIDER_HARD_LIMIT_S
