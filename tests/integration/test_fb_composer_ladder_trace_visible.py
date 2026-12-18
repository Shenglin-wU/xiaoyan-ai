"""通用 Web Agent §四 (整合層): the FB composer flow must produce a VISIBLE ladder trace
on the result (uia_invoke / bounds / visual / keyboard attempts), and a failure must not
say "next time" or ask the user to click. Driven through web_composer_agent.fill with an
injected ladder result so the trace assembly + router message are exercised offline.
"""

from __future__ import annotations

from app.agent import router
from app.agent import commit_flow as cf
from app.db import database

_DRAFT = "今天是端午節，祝大家佳節愉快，記得吃粽子、賽龍舟，闔家平安順心，端午安康！"


def test_fill_partial_shows_ladder_and_no_next_time(monkeypatch):
    conv = "t_fb_ladder"
    database.save_task_state(conv, {
        "draft_body": _DRAFT, "target_platform": "facebook",
        "pending_state": cf.DRAFT_PREVIEW,
        "pending_after_approval_action": "fill_then_confirm_commit"})
    monkeypatch.setattr("app.browser.web_task_entry.run",
                        lambda **k: {"result": "observed", "obstructions_handled": []})
    # ladder ran all methods and failed → partial with a full trace.
    ladder = [
        {"attempt_no": 1, "click_method": "uia_invoke", "why_failed": "invoke_unavailable",
         "editable_area_found": False},
        {"attempt_no": 2, "click_method": "bounds_center_click", "why_failed": "no_editable_after_click",
         "editable_area_found": False},
        {"attempt_no": 3, "click_method": "visual_text_click", "why_failed": "no_visual_target",
         "editable_area_found": False},
        {"attempt_no": 4, "click_method": "keyboard_focus", "why_failed": "keyboard_no_editable",
         "editable_area_found": False},
    ]
    monkeypatch.setattr("app.browser.web_composer_agent.fill",
                        lambda content, **k: {"intent": "form_fill", "platform": "facebook",
                                              "result": "partial", "why_stopped": "composer_not_opened",
                                              "compose_action_ladder_entered": True,
                                              "ladder_attempts_count": 4,
                                              "compose_action_ladder": ladder})
    res = router.handle_chat("OK", conv)
    main = (res.get("display_text", "") or "") + (res.get("friendly_message", "") or "")
    # honest: names what was tried, no "next time", no "you click it", draft kept.
    assert "UIA" in main and "座標點擊" in main and "視覺候選" in main and "鍵盤導覽" in main
    assert "下次" not in main and "下一次" not in main
    assert "自己點" not in main and "自己貼" not in main
    assert database.get_task_state(conv)["draft_body"] == _DRAFT
    # the ladder trace is on the task_context for the 查看執行過程 panel.
    tc = res["meta"]["task_context"]
    assert tc["compose_action_ladder_entered"] is True
    assert len(tc["compose_action_ladder"]) == 4
