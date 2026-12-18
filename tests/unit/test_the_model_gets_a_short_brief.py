"""The brief sent to the model says what matters, not how the machinery works.

The whole understanding object was dumped as JSON every turn - internal step ids,
timestamps, empty fields, three copies of the user's sentence - 3,700 characters of
「目前情境」 for 「咖啡還是茶」. And 「A 還是 B 比較好」 was classified as research,
so the turn was told to attach sources while the opinion directive said not to.
"""
from __future__ import annotations

from app.agent import router, understanding


def test_an_opinion_question_is_not_told_to_attach_sources():
    u = understanding.understand("你覺得早上喝咖啡還是喝茶比較好", {})
    brief = router._understanding_for_the_model(u)
    assert "來源" not in brief and "must_include_sources" not in brief


def test_an_everyday_choice_stays_on_the_fast_brain():
    """Moving 「咖啡還是茶」 to decision_support sent it to the reasoning model:
    8.5 s instead of 2.9 s, at a higher price per token."""
    from app.agent import brain_selector

    decision = brain_selector.decide("你覺得早上喝咖啡還是喝茶比較好")
    assert decision["tier"] == "fast", decision


def test_the_brief_keeps_meaning_and_drops_machinery():
    u = understanding.understand("幫我查新竹市東區最近的實價登錄，整理成表格", {})
    u["task_graph"] = {"task_id": "abc123", "created_at": "2026-09-25T00:00:00"}
    brief = router._understanding_for_the_model(u)
    assert "新竹市" in brief and "意圖" in brief
    for machinery in ("task_graph", "abc123", "created_at", "step_id", "{", "normalized_request"):
        assert machinery not in brief, machinery
    assert len(brief) < 600


def test_the_strategy_is_one_line():
    line = router._strategy_line({"primary_strategy": "official_structured_data",
                                  "fallback_strategies": ["web_read", "browser_form"],
                                  "max_strategy_switches": 3})
    assert "\n" not in line and "official_structured_data" in line and "web_read" in line
