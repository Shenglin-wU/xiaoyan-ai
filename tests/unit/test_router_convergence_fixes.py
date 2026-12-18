"""通用 Agent 核心 §六/§七 (router): FB wrong-focus produces a SPECIFIC honest reply
(focus on feed, not composer) and keeps the draft; real_price locks the official page
and runs the deterministic agent (trace shows official_page_locked / source_fallback_blocked)."""

from __future__ import annotations

from app.agent import commit_flow as cf
from app.agent import router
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


def test_fb_wrong_focus_message(monkeypatch):
    conv = "t_conv_wrongfocus"
    database.save_task_state(conv, {
        "draft_body": "今天是端午節，祝大家佳節愉快，記得吃粽子、賽龍舟，闔家平安順心，端午安康！",
        "target_platform": "facebook", "pending_state": cf.DRAFT_PREVIEW,
        "pending_after_approval_action": "fill_then_confirm_commit", "task_type": "social_post"})
    monkeypatch.setattr("app.browser.web_task_entry.run",
                        lambda **k: {"result": "observed", "obstructions_handled": []})
    monkeypatch.setattr("app.browser.web_composer_agent.fill",
                        lambda content, **k: {"intent": "form_fill", "platform": "facebook",
                                              "result": "partial",
                                              "why_stopped": "action_failed_wrong_focus",
                                              "wrong_focus_detected": True})
    res = router.handle_chat("OK", conv)
    main = (res.get("display_text", "") or "") + (res.get("friendly_message", "") or "")
    assert "動態牆文字" in main and "不是發文框" in main
    assert "無法可靠辨識" not in main          # specific, not the vague reason
    assert database.get_task_state(conv)["draft_body"]   # draft kept


def test_real_price_locked_and_deterministic(monkeypatch):
    conv = "t_conv_rp_lock"
    _brain(monkeypatch)
    monkeypatch.setattr("app.browser.web_task_entry.run",
                        lambda **k: {"result": "observed", "obstructions_handled": [],
                                     "browser_permission_prompt_detected": True,
                                     "permission_action": "block", "resumed_original_task": True})
    monkeypatch.setattr("app.browser.real_price_agent.run",
                        lambda parsed, **k: {"result": "partial",
                                             "why_stopped": "form_fields_not_detected",
                                             "fields_detected": [], "filled_fields": [],
                                             "candidate_count": 0})
    res = router.handle_chat("幫我查實價登錄 桃園市楊梅區中正路附近大樓的實價", conv)
    tr = res["meta"]["trace"]
    assert tr["official_page_locked"] is True
    assert tr["real_price"]["query_form_agent_entered"] is True
    assert tr["real_price"]["source_fallback_blocked"] is True
    main = (res.get("display_text", "") or "") + (res.get("friendly_message", "") or "")
    assert "異常" not in main                  # never "site/API abnormal"
