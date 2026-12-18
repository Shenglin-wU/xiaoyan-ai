"""Strategy controller + source selector + interrupt intent tests (B, E, §14)."""

from app.agent import (interrupt_intent, source_selector, strategy_controller,
                       strategy_planner)


# --- strategy controller (§14: repeated action → switch, never 換個說法) ---
def _plan():
    return {"primary_strategy": strategy_planner.WEB_READ,
            "fallback_strategies": [strategy_planner.BROWSER_FORM,
                                    strategy_planner.ALT_OFFICIAL],
            "max_strategy_switches": 3}


def test_first_candidate_failure_recovers_not_stops():
    d = strategy_controller.decide_next(plan_state=_plan(), switches_done=0,
                                        repeated=False, candidate_failed=True)
    assert d["action"] == strategy_controller.RETRY_RECOVER
    assert d["stop"] is False
    assert "換個說法" not in d["message"]


def test_repeated_action_switches_strategy():
    d = strategy_controller.decide_next(plan_state=_plan(), switches_done=0,
                                        repeated=True, candidate_failed=True)
    assert d["action"] == strategy_controller.SWITCH_STRATEGY
    assert d["strategy"] == strategy_planner.BROWSER_FORM
    assert "換個說法" not in d["message"]


def test_official_api_preferred_over_blocked_ui():
    d = strategy_controller.decide_next(plan_state=_plan(), switches_done=0,
                                        repeated=True, candidate_failed=True,
                                        official_api_available=True)
    assert d["action"] == strategy_controller.SWITCH_API


def test_stops_only_when_exhausted():
    plan = {"primary_strategy": "x", "fallback_strategies": [], "max_strategy_switches": 0}
    d = strategy_controller.decide_next(plan_state=plan, switches_done=0,
                                        repeated=True, candidate_failed=True,
                                        budget_stop=True)
    assert d["action"] == strategy_controller.STOP and d["stop"] is True
    assert "換個說法" not in d["message"]


# --- source selector (§2: never open a guessed / bad URL) ---
def test_next_source_skips_invalid_and_dead():
    res = source_selector.next_source(
        ["not a url", "http://xn--bad.example", "https://data.gov.tw/dataset/123"],
        dead={"https://dead.example"})
    assert res["url"] == "https://data.gov.tw/dataset/123"
    assert len(res["skipped"]) == 2


def test_no_valid_source_returns_none_not_a_guess():
    res = source_selector.next_source(["javascript:void(0)", "ftp://x/y"])
    assert res["url"] is None and res["reason"] == "no_valid_source"


def test_abandon_irrelevant_source():
    d = source_selector.should_abandon_source("https://x.example", status=404)
    assert d["abandon"] and "http_404" in d["reasons"]


# --- interrupt intent (§6) ---
def test_cancel_publish_priority():
    r = interrupt_intent.classify("先不要發")
    assert r["is_interrupt"] and r["kind"] == interrupt_intent.CANCEL
    assert r["scope"] == "publish"


def test_plain_stop_is_cancel():
    assert interrupt_intent.classify("停")["kind"] == interrupt_intent.CANCEL
    assert interrupt_intent.classify("取消")["kind"] == interrupt_intent.CANCEL


def test_correction_detected():
    r = interrupt_intent.classify("是楊梅，不是台北")
    assert r["is_interrupt"] and r["kind"] == interrupt_intent.CORRECT


def test_redirect_and_constrain():
    assert interrupt_intent.classify("換官方資料")["kind"] == interrupt_intent.REDIRECT
    assert interrupt_intent.classify("不要開瀏覽器")["kind"] == interrupt_intent.CONSTRAIN


def test_normal_request_is_not_interrupt():
    assert interrupt_intent.classify("幫我查中正路大樓均價")["is_interrupt"] is False
