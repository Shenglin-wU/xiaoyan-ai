"""Opening a program and then doing things in it is one task, not "open an app" (2026-12-02).

「幫我打開記事本，輸入『…』，然後存成『….txt』。」 reached the agent loop labelled `open_app`:
the goal it was given was 「開啟指定的應用程式」, its only success condition 「應用程式視窗已出現」,
the reply was to be one or two sentences, and each model round had the 10-second deadline of a
one-step command. The typing and the saving were in no plan. Now such a sentence is
`operate_app`: the whole request is the goal and the work is checked step by step, ending with
the file on disk. A bare 「打開記事本」 is unchanged.

Offline: no model is called and no window is touched.
"""

from __future__ import annotations

import pytest

from app.agent import channel_selector, latency_policy, router, tool_selection, understanding

NOTEPAD_TASK = "幫我打開記事本，輸入『今天完成小言 AI 自主操作測試』，然後存成『小言測試紀錄.txt』。"


@pytest.mark.parametrize("text", [
    NOTEPAD_TASK,
    "打開記事本，然後打上今天的待辦事項",
])
def test_opening_a_program_and_doing_more_in_it_is_one_task(text):
    u = understanding.understand(text, {})
    assert u["intent"] == "operate_app", text
    assert u["goal"] == text, "the whole request is the goal"
    assert not understanding.answer_on_screen(text, u["intent"])


def test_the_success_conditions_end_with_the_file_on_disk():
    conditions = understanding.understand(NOTEPAD_TASK, {})["success_conditions"]
    assert any("每一個交代的步驟" in c for c in conditions)
    assert any("磁碟" in c and "內容" in c for c in conditions)
    assert any("完整路徑" in c for c in conditions)
    assert "應用程式視窗已出現" not in conditions


@pytest.mark.parametrize("text", ["幫我打開記事本", "打開小算盤", "開啟記事本"])
def test_only_opening_stays_as_it_was(text):
    u = understanding.understand(text, {})
    assert u["intent"] == "open_app", text
    assert u["success_conditions"][0] == "應用程式視窗已出現"


def test_its_tools_channel_and_deadline():
    assert {"desktop", "files"} <= tool_selection.select_families(NOTEPAD_TASK, {"intent": "operate_app"}, "")
    assert channel_selector._INTENT_CHANNELS["operate_app"] == [channel_selector.DESKTOP_UIA]
    # one model round may take the ordinary 20 s, not the 10 s of a one-step command
    assert latency_policy.provider_timeout_s({"intent": "operate_app"}) == latency_policy.DEFAULT_TIMEOUT_S
    assert latency_policy.provider_timeout_s({"intent": "open_app"}) == latency_policy.DETERMINISTIC_PLANNING_TIMEOUT_S
    assert router._skip_web_preflight_for_local_desktop(NOTEPAD_TASK, {"intent": "operate_app"})


def test_the_real_router_hands_the_model_the_whole_task(monkeypatch):
    """Through the router, with the model and every screen channel stood in for."""
    from app.browser import runtime_router
    from app.desktop import service as desktop

    sent, seen = [], {}
    monkeypatch.setattr(desktop, "execute", lambda cmd, payload=None: sent.append(cmd) or {"success": False})
    monkeypatch.setattr(runtime_router, "execute", lambda *a, **k: sent.append("browser") or {"success": False})

    class _P:
        name, model = "gemini", "stand-in"

    def loop(provider, message, **kw):
        seen.update(kw)
        return {"status": "done", "friendly_message": "（stand-in）", "steps": [], "confirmation": None,
                "context_update": {}, "meta": {}}

    monkeypatch.setattr(router, "select_provider", lambda: (_P(), ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(router.loop, "run_tool_loop", loop)
    router.handle_chat(NOTEPAD_TASK, "operate-app-router")
    assert seen["task_profile"]["intent"] == "operate_app"
    assert NOTEPAD_TASK in str(seen.get("context_note") or "")
    assert "開啟指定的應用程式" not in str(seen.get("context_note") or "")
    assert sent == [], "nothing was operated before the model decided"
