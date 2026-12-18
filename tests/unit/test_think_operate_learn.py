"""A live run of think / operate / learn found four things wrong.

「打開記事本，輸入…」 typed into the user's own open document and saved it. 「打開
小算盤幫我算…」 was searched for on disk. 「如果會下雨就提醒我帶傘」 was answered as
the weather of a place called 「台北如果會就提醒我早上七點」. And 「以後回答我用條列式」
was acknowledged and never stored.
"""
from __future__ import annotations

from app.agent import direct_local_tasks, user_memory, weather_direct
from app.desktop import worker


def test_a_weather_question_with_a_condition_goes_to_the_model(monkeypatch):
    from app.tools import registry

    def must_not_run(*a, **k):
        raise AssertionError("the shortcut must stand down")

    monkeypatch.setattr(registry, "dispatch", must_not_run)
    assert weather_direct.maybe_handle("查一下明天台北會不會下雨，如果會下雨就提醒我明天早上七點帶傘", "c") is None
    assert weather_direct.maybe_handle("明天台北天氣如何，然後幫我排行程", "c") is None
    assert weather_direct._COMPOUND.search("明天台北會下雨嗎") is None


def test_opening_a_program_is_not_a_file_search():
    assert direct_local_tasks._names_an_app("小算盤，幫我算 1234 乘以 5678")
    assert direct_local_tasks._names_an_app("檔案總管，進到下載資料夾")
    assert not direct_local_tasks._names_an_app("成交報表.xlsx")
    assert not direct_local_tasks._names_an_app("下載資料夾的照片")
    assert direct_local_tasks._open_any_local_item("打開小算盤，幫我算 1234 乘以 5678", "c") is None
    assert direct_local_tasks._open_any_local_item("打開檔案總管，進到下載資料夾", "c") is None


def test_editors_get_a_window_of_their_own():
    assert "notepad.exe" in worker._NEW_WINDOW_APPS and "mspaint.exe" in worker._NEW_WINDOW_APPS
    assert "chrome.exe" not in worker._NEW_WINDOW_APPS


def test_a_reply_style_is_remembered():
    facts = user_memory.extract("以後回答我盡量用條列式，不要長篇大論")["facts"]
    assert any(f["kind"] == user_memory.PREFERENCE and f["key"] == "reply_style" for f in facts)
    assert not any(f["key"] == "reply_style" for f in user_memory.extract("以後再討論重點")["facts"])
    assert not any(f["key"] == "reply_style"
                   for f in user_memory.extract("你以後會用條列式回答嗎？")["facts"])


def test_the_reply_style_travels_with_every_question():
    memories = [{"kind": user_memory.PREFERENCE, "key": "reply_style", "value": "以後回答用條列式"},
                {"kind": user_memory.HABIT, "key": "x", "value": "早上喝咖啡"}]
    chosen = user_memory.select_relevant("介紹一下什麼是 ETF", memories, limit=1)
    assert chosen[0]["key"] == "reply_style"
    assert "回覆偏好" in user_memory.recall_note(chosen)


def test_saving_never_overwrites_and_is_a_create():
    from app.agent import safety
    from app.tools import registry

    registry.ensure_loaded()
    assert registry.get("desktop_save_as").risk_level == "low"
    assert safety._TOOL_ACTION.get("desktop_save_as") == "create"
