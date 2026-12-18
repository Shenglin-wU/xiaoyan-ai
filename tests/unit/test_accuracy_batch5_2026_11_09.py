"""Batch 5 of the accuracy benchmark: the way people really type."""

from __future__ import annotations

import pytest

from app.agent import weather_direct


@pytest.mark.parametrize("text, place", [
    ("幫我查一下明天台中天氣狀況如合", "台中"),     # 如何 mistyped; 狀況 after the weather word
    ("台中明天天氣如合", "台中"),
    ("台中天氣狀況", "台中"),
    ("天氣 台中", "台中"),                          # nothing before: the words after are the place
    ("明天台北會不會下雨", "台北"),
    ("楊梅明天會下雨嗎", "楊梅"),
    ("查台北的天氣", "台北"),
])
def test_the_place_comes_before_the_weather_words(text, place):
    assert weather_direct._location(text) == place


def _fresh(monkeypatch):
    from app.agent import model_availability as m

    store: dict = {}
    monkeypatch.setattr(m, "_load", lambda: store.get("d", {}))
    monkeypatch.setattr(m, "_save", lambda d: store.__setitem__("d", d))
    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(m, "_now", lambda: clock["t"])
    m._ANSWER_NOTED.clear()
    return m, clock


CHAIN = ("gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3-flash-preview")


def test_a_free_key_keeps_a_model_that_hangs_again_and_again_at_the_back(monkeypatch):
    m, clock = _fresh(monkeypatch)
    m.mark_free_key("gemini")
    m.mark_busy("gemini", "gemini-3.8-flash")
    clock["t"] += 600
    m.mark_answered("gemini", "gemini-3.8-flash")          # answered once in between
    assert m.walk_order("gemini", CHAIN)[0] == "gemini-3.8-flash"
    clock["t"] += 600
    m.mark_busy("gemini", "gemini-3.8-flash")              # and held a request again
    clock["t"] += 600
    m._ANSWER_NOTED.clear()
    m.mark_answered("gemini", "gemini-3.8-flash")
    order = m.walk_order("gemini", CHAIN)
    assert order[-1] == "gemini-3.8-flash", order
    assert m.start_model("gemini", "gemini-3.8-flash", CHAIN) != "gemini-3.8-flash"


def test_a_paid_key_is_not_affected(monkeypatch):
    m, clock = _fresh(monkeypatch)
    for _ in range(3):
        m.mark_busy("gemini", "gemini-3.8-flash")
        clock["t"] += 600
        m._ANSWER_NOTED.clear()
        m.mark_answered("gemini", "gemini-3.8-flash")
    assert m.walk_order("gemini", CHAIN)[0] == "gemini-3.8-flash"
    assert m.start_model("gemini", "gemini-3.8-flash", CHAIN) == "gemini-3.8-flash"


def test_a_used_up_minute_is_remembered_for_the_next_turn(monkeypatch):
    import time

    from app.agent.providers import gemini

    monkeypatch.setattr(gemini, "_MINUTE_OUT", {})
    first = gemini._next_free_model("")
    assert first
    gemini.note_minute_used_up(first, time.time() + 30)
    assert first in gemini.minute_used_up()
    assert gemini._next_free_model("") != first           # another model with its own minute
    gemini.note_minute_used_up(first, time.time() - 1)
    gemini._MINUTE_OUT[first] = time.time() - 1
    assert first not in gemini.minute_used_up()           # Google's 「retry in Ns」 has passed


@pytest.mark.parametrize("rule", ["***", "---", "___", "* * *", "— — —"])
def test_a_markdown_divider_never_reaches_the_owner(rule):
    from app.agent import response_formatter

    out = response_formatter.format_reply(f"以下是訊息：\n\n{rule}\n\n主管您好，我明天請假。\n\n{rule}\n\n祝早日康復！")
    assert rule.replace(" ", "")[:2] not in out["display_text"].replace(" ", "")
    assert "主管您好，我明天請假。" in out["display_text"]


def test_bold_words_are_not_a_divider():
    from app.agent import response_formatter

    assert response_formatter.format_reply("***重點***在這")["display_text"] == "重點在這"
    assert response_formatter.format_reply("2**10 是 1024")["display_text"] == "2**10 是 1024"


@pytest.mark.parametrize("text", ["幫偶寫一個跟主管請假的line訊息 明天身體不舒服", "幫我寫一個跟主管請假的LINE訊息",
                                  "用LINE傳訊息給媽媽說我晚點到", "打開LINE"])
def test_a_line_message_never_opens_line_me(text):
    from app.agent import target_resolver

    assert target_resolver.resolve(text)["target_url"] == ""


def test_writing_a_line_message_is_writing():
    from app.agent import target_resolver

    assert target_resolver.resolve("幫我寫一個跟主管請假的LINE訊息")["task_type"] == "content_task"
    assert target_resolver.resolve("用LINE傳訊息給媽媽說我晚點到")["task_type"] == "send_message"
    assert target_resolver.resolve("打開LINE網頁")["target_url"] == "https://line.me/"


def test_a_second_ask_after_the_weather_words_keeps_the_sentence():
    assert weather_direct._location("高雄天氣和空氣品質") != "高雄"


def test_a_made_file_named_without_its_number_is_that_file(tmp_path, monkeypatch):
    import time

    from app.files import undo_journal

    made = tmp_path / "飲品清單_1794194683.xlsx"
    made.write_bytes(b"PK")
    monkeypatch.setattr(undo_journal, "_load", lambda: [{"at": time.time(), "created": [str(made)]}])
    assert undo_journal.recently_made_named(tmp_path / "飲品清單.xlsx") == str(made)
    assert undo_journal.recently_made_named("飲品清單.xlsx") == str(made)
    assert undo_journal.recently_made_named(tmp_path / "飲品.xlsx") == ""
    assert undo_journal.recently_made_named(made) == ""                 # it exists: unchanged


def test_one_verified_action_that_was_the_whole_request_is_the_reply(monkeypatch):
    from app.agent import loop, turn_context

    step = {"tool": "file_rename", "success": True, "verified": True, "answer_ready": True,
            "answer_text": "已把「會議紀錄.txt」改名成「2026會議紀錄.txt」（在 C:\\x）。", "summary": "s"}
    turn_context.set_owner_text("把桌面的「小言準確度測試」資料夾裡的 會議紀錄.txt 改名成 2026會議紀錄.txt")
    assert loop._one_action_done(step)
    turn_context.set_owner_text("把會議紀錄.txt 改名，然後搬到文件")          # a second request
    assert not loop._one_action_done(step)
    turn_context.set_owner_text("把會議紀錄.txt 改名成 2026會議紀錄.txt")
    assert not loop._one_action_done({**step, "verified": False})
    assert not loop._one_action_done({**step, "tool": "file_list"})


def test_a_file_action_says_what_it_did(tmp_path, monkeypatch):
    from app.files import workspace_policy
    from app.tools import files

    monkeypatch.setattr(workspace_policy, "can_organize", lambda p: True)
    monkeypatch.setattr(workspace_policy, "can_write", lambda p: True)
    f = tmp_path / "會議紀錄.txt"
    f.write_text("x", encoding="utf-8")
    r = files._rename({"path": str(f), "new_name": "2026會議紀錄.txt"})
    assert r.success and r.data["answer_text"].startswith("已把「會議紀錄.txt」改名成「2026會議紀錄.txt」")
    d = files._mkdir({"path": str(tmp_path / "旅遊")})
    assert d.success and "「旅遊」" in d.data["answer_text"]


@pytest.mark.parametrize("said, a_date", [
    ("我下週二有什麼行程？", False), ("改成四點", False), ("下週二是幾號？", True),
    ("2026 年 12 月 1 日是星期幾？", True), ("距離過年還有幾天", True), ("明天天氣如何？", False),
])
def test_only_a_question_about_the_date_is_answered_by_the_date(said, a_date):
    from app.agent import turn_context
    from app.tools import calendar_tool

    turn_context.set_owner_text(said)
    assert calendar_tool._asks_for_a_date() is a_date
