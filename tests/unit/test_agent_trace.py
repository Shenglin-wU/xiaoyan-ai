"""通用 Agent 核心 §九: the unified AgentTrace carries all diagnostic fields assembled
from the real layer outputs (perception / gateway / verifier), so the UI shows which
layer served and why it failed."""

from __future__ import annotations

from app.agent import agent_trace as at


def test_new_has_all_diagnostic_fields():
    tr = at.new(task_id="t1", task_type="web_form", agent_type="web_form_agent")
    for k in ("task_id", "task_type", "agent_type", "gateway_used", "perception_sources",
              "dom_available", "dom_reason", "dom_candidates_count", "uia_candidates_count",
              "vision_candidates_count", "selected_action", "action_executor_used",
              "verifier_result", "blocked_by", "why_failed", "next_fallback", "pipeline"):
        assert k in tr
    assert tr["pipeline"][0] == "intent_understanding"
    assert tr["pipeline"][-1] == "response"


def test_from_perception_dom():
    tr = at.from_perception(at.new(), {"perception_sources": ["dom"],
                                       "dom_candidates_count": 96, "dom_reason": ""})
    assert tr["dom_available"] is True and tr["dom_candidates_count"] == 96


def test_from_perception_empty_sets_fallback():
    tr = at.from_perception(at.new(), {"perception_sources": [], "dom_reason": "no_cdp"})
    assert tr["dom_available"] is False and tr["next_fallback"] == "uia_or_vision"


def test_from_gateway_blocked():
    tr = at.from_gateway(at.new(), {"gateway_trace": {"status": "blocked",
                                                      "why_failed": "official_page_lock"}})
    assert tr["gateway_used"] is True and tr["blocked_by"] == "official_page_lock"


def test_action_and_verifier_and_fail():
    tr = at.new()
    at.set_action(tr, selected="query_form_fill_search", executor="dom_action_executor")
    at.set_verifier(tr, "result_table_found")
    at.fail(tr, "result_table_not_found", next_fallback="uia_or_vision")
    assert tr["selected_action"] == "query_form_fill_search"
    assert tr["action_executor_used"] == "dom_action_executor"
    assert tr["verifier_result"] == "result_table_found"
    assert tr["why_failed"] == "result_table_not_found"
    assert tr["next_fallback"] == "uia_or_vision"
