"""Core review of 2026-10-21 (owner: 「檢查底層邏輯 是否還有可優化空間」): measured on
the installed copy's 178 turns, then fixed."""

from __future__ import annotations

from app.agent import loop, tool_selection
from app.tools.results import ToolResult


def test_a_lookup_whose_summary_is_the_answer_ends_the_turn_in_one_round():
    steps: list[dict] = []
    loop._trace(steps, "p", "exchange_rate", ToolResult(success=True, verified=True, summary="1 JPY ≈ 0.21 TWD。"))
    loop._trace(steps, "p", "weather", ToolResult(success=True, verified=True, summary="未來幾天…"))
    loop._trace(steps, "p", "memory_update", ToolResult(success=True, verified=False, summary="已記住"))
    assert [s["answer_ready"] for s in steps] == [True, False, False]   # unverified never
    loop._trace(steps, "p", "calendar_add_event", ToolResult(
        success=True, verified=True, summary="已排進行事曆：…（…browser_open_prefilled…）",
        data={"answer_ready": True, "answer_text": "已排進行事曆：…"}))
    assert steps[-1]["answer_text"] == "已排進行事曆：…"


def test_the_prompt_starts_the_same_every_turn():
    first = loop._identity_line()
    assert "現在時間" not in first                       # the clock moved to the end


def test_tools_go_out_in_one_fixed_order():
    schemas = [{"name": n} for n in ("video_edit", "file_list", "web_search", "weather", "browser_click")]
    a = [s["name"] for s in tool_selection.narrow(schemas, {"files", "browser", "media"})]
    b = [s["name"] for s in tool_selection.narrow(list(reversed(schemas)), {"media", "files", "browser"})]
    assert a == b and a.index("web_search") < a.index("browser_click")   # always-on first


def test_a_post_starts_with_the_browser_tools_in_hand():
    for intent in ("publish_content", "research_write_and_publish", "upload_media"):
        assert "browser" in tool_selection.select_families("幫我發一篇", {"intent": intent}, "x")


def test_rare_lookups_come_by_their_own_words():
    def fams(m):
        return tool_selection.select_families(m, {}, "x")
    for m in ("這張發票有中嗎 12345678", "今天空氣品質如何", "剛剛是不是地震", "這封簡訊是詐騙嗎",
              "幫我安裝 7-Zip", "換成男生的聲音", "https://bit.ly/abc 這個連結安全嗎"):
        assert "lookups" in fams(m), m
    for m in ("明天台北天氣", "幫我寫一封信給老師", "把桌面的照片按日期分資料夾"):
        assert "lookups" not in fams(m), m
    assert "lookups" in tool_selection.select_families("", {"intent": "safety_check"}, "x")


def test_a_taiwan_place_nobody_said_is_not_looked_up(monkeypatch):
    from app.agent import turn_context
    from app.db import database
    from app.tools import weather

    monkeypatch.setattr(database, "get_setting", lambda k, d=None: None)
    monkeypatch.setattr(database, "list_user_memories", lambda *a, **k: [])
    turn_context.set_owner_text("今天 天氣")
    assert not weather._owner_named("台北市")
    turn_context.set_owner_text("楊梅明天會下雨嗎")
    assert weather._owner_named("桃園市楊梅區")
    turn_context.set_owner_text("臺北今天熱嗎")
    assert weather._owner_named("台北")
    turn_context.set_owner_text("今天 天氣")
    r = weather._weather({"location": "台北"})
    assert not r.success and r.error_type == "location_not_said"


def test_every_route_knows_what_the_owner_said(monkeypatch):
    """The weather shortcut runs before the loop, on a pooled request thread that still
    held an earlier turn's words: 「今天台北天氣如何？」 was refused as a place nobody
    named, and the note meant for the model was shown as the reply (0.1.81)."""
    from app.agent import router, turn_context

    seen = {}

    def decide(message, conversation_id="", **_k):
        seen["owner"] = turn_context.owner_text()
        return {"status": "成功", "friendly_message": "ok", "steps": [], "meta": {}}

    monkeypatch.setattr(router, "_execute_turn_decision", decide)
    turn_context.set_owner_text("今天 天氣")
    router._execute_turn_core("今天台北天氣如何？", "owner-words-test")
    assert seen["owner"] == "今天台北天氣如何？"


def test_the_place_question_is_written_to_the_owner(monkeypatch):
    from app.agent import turn_context
    from app.db import database
    from app.tools import weather

    monkeypatch.setattr(database, "get_setting", lambda k, d=None: None)
    monkeypatch.setattr(database, "list_user_memories", lambda *a, **k: [])
    turn_context.set_owner_text("今天 天氣")
    r = weather._weather({"location": "台北"})
    assert "使用者" not in r.error_message and "猜" not in r.error_message
