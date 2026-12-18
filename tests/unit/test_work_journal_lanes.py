"""Work sorted into lanes and recorded (2026-11-07, owner: 「分類歸檔的動作也加進去」)."""

from __future__ import annotations

import datetime as dt
import time

import pytest

from app.agent import progress, tool_selection
from app.agent import work_journal as journal


@pytest.fixture(autouse=True)
def _fresh():
    journal._write_json(journal._journal_path(), [])
    journal._write_json(journal._lanes_path(), [])
    yield
    journal._write_json(journal._journal_path(), [])
    journal._write_json(journal._lanes_path(), [])


@pytest.mark.parametrize("request_text, lane", [
    ("幫我把這個月的發票記帳", "財務"),
    ("幫客戶寫一份報價單", "客戶接案"),
    ("幫我寫一篇 FB 貼文介紹楊梅的物件", "客戶接案"),
    ("幫我剪一支短影音", "內容創作"),
    ("幫我寫一篇部落格文章", "內容創作"),
    ("幫我把桌面的檔案整理一下", "臨時交辦"),
    ("每週一整理週報", "例行工作"),
    ("幫我訂明天中午的餐廳", "生活"),
    ("feedback 的意見整理", "臨時交辦"),          # 「fb」 inside a word is not Facebook
])
def test_a_request_goes_to_its_lane(request_text, lane):
    assert journal.lane_for(request_text) == lane


def test_a_booked_run_is_routine_work():
    assert journal.lane_for("幫我剪一支短影音", routine=True) == "例行工作"


def test_a_lane_set_by_the_owner_comes_with_its_way_of_working():
    assert journal.set_lane("社區", words=["社區", "管委會"], how="公告都要先給我看")["ok"]
    assert journal.lane_for("幫管委會寫停水公告") == "社區"
    assert "公告都要先給我看" in journal.how_note("幫管委會寫停水公告")
    assert journal.how_note("幫我剪一支短影音") == ""
    assert journal.lanes()[-1]["name"] == journal.DEFAULT_LANE       # the catch-all stays last
    assert not journal.set_lane(journal.DEFAULT_LANE, remove=True)["ok"]
    assert journal.set_lane("社區", rename_to="社區事務")["ok"]
    assert journal.lane_for("幫管委會寫停水公告") == "社區事務"


def _turn(status, tools, files=()):
    return {"status": status, "steps": [{"tool": t, "success": True} for t in tools],
            "context_update": {"_made_files": list(files)}}


def _wait_for(n):
    for _ in range(50):
        if len(journal._load()) >= n:
            return
        time.sleep(0.02)


def test_only_work_is_recorded_not_a_lookup_nor_a_question_waiting():
    journal.note_turn("今天台北天氣如何", _turn(progress.DONE, ["weather"]))
    journal.note_turn("幫我刪掉這個檔案", {**_turn(progress.DONE, ["file_move_to_recycle_bin"]),
                                     "confirmation": {"id": "x"}})
    journal.note_turn("幫我做記帳表", _turn(progress.DONE, ["data_analyze", "create_spreadsheet"],
                                       ["C:/x/記帳.xlsx"]))
    _wait_for(1)
    time.sleep(0.1)
    kept = journal._load()
    assert [e["request"] for e in kept] == ["幫我做記帳表"]
    assert kept[0]["lane"] == "財務" and kept[0]["files"] == ["C:/x/記帳.xlsx"]


def test_a_secret_in_the_request_is_never_kept():
    assert journal.record("幫我登入，密碼是 Abc12345!xyz", outcome="done") is None


def test_periods_count_from_the_local_calendar():
    now = dt.datetime(2026, 11, 7, 10, 0)
    journal.record("幫我做週報", outcome="done", at=dt.datetime(2026, 11, 6, 9).timestamp())
    journal.record("幫我做月報", outcome="done", at=dt.datetime(2026, 10, 20, 9).timestamp())
    assert [e["request"] for e in journal.entries("week", now=now)] == ["幫我做週報"]
    assert [e["request"] for e in journal.entries("last_month", now=now)] == ["幫我做月報"]
    assert journal.tally(journal.entries("all", now=now)) == {"例行工作": 2}


@pytest.mark.parametrize("text", ["這週你幫我做了哪些事", "上個月做了什麼工作", "把這個月做好的檔案歸檔",
                                  "幫我新增一個工作類別"])
def test_the_journal_tools_are_on_hand_when_asked(text):
    assert "journal" in tool_selection.select_families(text, {}, "c-journal")
