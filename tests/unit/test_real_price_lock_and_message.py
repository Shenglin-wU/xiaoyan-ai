"""通用 Agent 核心 §五/§5.4 (router): a real-price turn locks the official page (blocking
later source-fallback at runtime_router) and, when no fields are read, gives the exact
honest message — never 'tried other sources / try 樂屋網 / do it yourself'."""

from __future__ import annotations

import json

from app.agent import router
from app.browser import official_page_lock as opl
from app.db import database


class _P:
    name = "claude"
    def build_initial_messages(self, *a, **k):
        return []


def _brain(monkeypatch):
    monkeypatch.setattr(router, "select_provider", lambda: (_P(), ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(router.loop, "run_tool_loop",
                        lambda *a, **k: {"status": "已完成", "friendly_message": "", "steps": [],
                                         "confirmation": None, "context_update": {}, "meta": {}})


def test_real_price_locks_and_honest_message(monkeypatch):
    conv = "t_rp_lock_msg"
    _brain(monkeypatch)
    monkeypatch.setattr("app.browser.web_task_entry.run",
                        lambda **k: {"result": "observed", "obstructions_handled": []})
    monkeypatch.setattr("app.browser.real_price_agent.run",
                        lambda parsed, **k: {"result": "partial",
                                             "why_stopped": "form_fields_not_detected",
                                             "fields_detected": [], "filled_fields": [],
                                             "candidate_count": 0, "dom_candidates_count": 0,
                                             "uia_candidates_count": 0, "vision_candidates_count": 0})
    res = router.handle_chat("幫我查實價登錄 桃園市楊梅區中正路附近大樓的實價", conv)
    # the official page is locked for this conversation.
    assert opl.is_locked(conv) is True
    main = (res.get("display_text", "") or "") + (res.get("friendly_message", "") or "")
    # Was: the reply had to name DOM, UIA and Vision. That put internal backend
    # names in front of the owner, and the jargon filter then removed 「DOM」 —
    # leaving 「但 、UIA、Vision」 on screen. What must hold is that the page is
    # locked, the location survives, and nothing was fabricated.
    assert "官方" in main and "不會跑去別的來源" in main
    assert "中正路" in main
    assert "沒有編一個結果" in main
    for jargon in ("DOM", "UIA", "Vision", "selector", "locator"):
        assert jargon not in main, jargon
    assert "樂屋網" not in main and "你自己" not in main and "異常" not in main
    tr = res["meta"]["trace"]["real_price"]
    assert tr["source_fallback_blocked"] is True and tr["gateway_used"] is True
    assert "dom_form_candidates_count" in tr
    # the unified AgentTrace (§九) is attached and diagnostic.
    a = res["meta"]["trace"]["agent_trace"]
    assert a["task_type"] == "real_price_query" and a["agent_type"] == "web_form_agent"
    assert a["gateway_used"] is True and a["why_failed"] == "form_fields_not_detected"
    assert a["next_fallback"] == "uia_or_vision"


def test_real_price_success_uses_realtor_report_format(monkeypatch):
    conv = "t_rp_success_report_format"
    _brain(monkeypatch)
    monkeypatch.setattr("app.browser.web_task_entry.run",
                        lambda **k: {"result": "observed", "obstructions_handled": []})
    monkeypatch.setattr("app.browser.real_price_agent.run",
                        lambda parsed, **k: {"result": "success",
                                             "summary": "近一年大樓成交均價約每坪 32 萬。",
                                             "fields_detected": ["縣市", "行政區", "路段"],
                                             "filled_fields": ["桃園市", "楊梅區", "中正路"],
                                             "candidate_count": 3,
                                             "dom_candidates_count": 3})

    res = router.handle_chat("幫我查實價登錄 桃園市楊梅區中正路附近大樓的實價", conv)
    main = (res.get("display_text", "") or "") + (res.get("friendly_message", "") or "")

    assert "查詢目標" in main
    assert "結果摘要" in main
    assert "近一年大樓成交均價" in main
    assert "PDF" in main and "Word" in main and "簡報" in main
    assert res["meta"]["reason"] == "real_price_success"


def test_stream_real_price_uses_same_official_form_agent(monkeypatch):
    conv = "t_rp_stream_parity"
    _brain(monkeypatch)
    monkeypatch.setattr(
        "app.browser.web_task_entry.run",
        lambda **k: {"result": "observed", "obstructions_handled": []},
    )
    monkeypatch.setattr(
        "app.browser.real_price_agent.run",
        lambda parsed, **k: {
            "result": "success",
            "summary": "近一年大樓成交均價約每坪 32 萬。",
            "fields_detected": ["縣市", "行政區", "路段"],
            "filled_fields": ["桃園市", "楊梅區", "中正路"],
            "candidate_count": 3,
            "dom_candidates_count": 3,
        },
    )

    frames = list(router.handle_chat_stream(
        "幫我查實價登錄 桃園市楊梅區中正路附近大樓的實價", conv))
    payloads = [
        json.loads(frame.removeprefix("data: ").strip())
        for frame in frames if frame.startswith("data: ")
    ]
    result = next(item["result"] for item in payloads if item.get("event") == "result")

    assert result["meta"]["reason"] == "real_price_success"
    assert result["meta"]["trace"]["real_price"]["query_form_agent_entered"] is True
    assert opl.is_locked(conv) is True


def test_next_non_realprice_turn_unlocks(monkeypatch):
    conv = "t_rp_unlock"
    _brain(monkeypatch)
    opl.lock(conv, "https://lvr.land.moi.gov.tw/")
    monkeypatch.setattr("app.browser.web_task_entry.run", lambda **k: {"result": "observed"})
    # a YouTube/other turn (or a neutral greeting) must release the lock so it isn't blocked.
    router.handle_chat("你好", conv)
    assert opl.is_locked(conv) is False
