"""Round 10 (live): 「裡麵包含」 in a reply, a voice line cut to 「讀了「」 after a URL,
「10點 AM」 inside English, and a batch rename confirmed as 「搬移」.
"""

from __future__ import annotations

import pytest

from app.agent import confirmation_summary, language
from app.agent import voice_response_planner as v


def test_text_that_is_already_traditional_is_left_alone():
    if language._s2tw_converter() is None:
        pytest.skip("OpenCC not installed")
    assert language.to_zh_hant("下載資料夾裡面包含不少合約") == "下載資料夾裡面包含不少合約"
    assert language.to_zh_hant("我们在这里") == "我們在這裡"
    assert language.to_zh_hant("距离五公里") == "距離五公里"


def test_a_url_does_not_take_the_chinese_after_it_with_it():
    spoken = v.to_speakable("我讀了「https://www.python.org/about/」（只讀你給的公開網址）：這頁在介紹 Python。",
                            assistant_name="小言", user_title="")
    assert "「」" not in spoken and "只讀你給的公開網址" in spoken and "http" not in spoken


def test_english_times_stay_english():
    spoken = v.to_speakable('翻譯："Meet at 10:00 AM next Monday."', assistant_name="小言", user_title="")
    assert "10:00 AM" in spoken and "10點" not in spoken
    assert "10點" in v.to_speakable("明天 10:00 開會。", assistant_name="小言", user_title="")


def test_asking_what_is_booked_lists_instead_of_booking():
    from app.agent import routine_intent

    for asked in ("明天有什麼提醒嗎？", "我今天還有幾個提醒", "提醒有哪些"):
        assert routine_intent.classify(asked).get("kind") == "list", asked
    # A question about 行程 is the calendar's (it lists events and reminders); never a booking.
    got = routine_intent.classify("這週有沒有行程？")
    assert got.get("kind") is None and got.get("reason") == "calendar_event"
    assert routine_intent.classify("明天早上九點提醒我開會").get("kind") == "create_once"
    assert routine_intent.classify("提醒我查看信箱").get("kind") != "list"


def test_a_batch_rename_is_called_a_rename():
    moves = [{"src": f"C:\\d\\p\\IMG_{1000 + i}.jpg", "dst": f"C:\\d\\p\\2026-03-0{i + 1}_1.jpg"} for i in range(3)]
    text = confirmation_summary.prompt([{"name": "file_move_many", "arguments": {"moves": moves},
                                         "description": "一次搬移多個檔案。"}])
    assert "3 個檔案改名" in text and "IMG_1000.jpg → 2026-03-01_1.jpg" in text
    assert "搬移" not in text, "a rename is not also called a move"


def test_a_question_about_tomorrow_is_answered_for_tomorrow():
    from datetime import date, datetime, timedelta, timezone

    from app.agent import router

    tomorrow = date.today() + timedelta(days=1)
    assert router._asked_day("明天有什麼提醒嗎？") == (tomorrow, "明天")
    assert router._asked_day("有哪些提醒") is None
    local_noon = datetime.combine(tomorrow, datetime.min.time()).replace(hour=12).astimezone()
    utc_naive = local_noon.astimezone(timezone.utc).replace(tzinfo=None).isoformat()
    assert router._falls_on({"schedule_type": "once", "next_run_at": utc_naive}, tomorrow)
    assert not router._falls_on({"schedule_type": "once", "next_run_at": "2027-01-01T01:00:00"}, tomorrow)
    assert router._falls_on({"schedule_type": "daily"}, tomorrow)
    assert not router._falls_on({"schedule_type": "daily", "enabled": False}, tomorrow)


def test_a_bulleted_list_is_counted_not_read():
    spoken = v.to_speakable("現在的例行任務： ・1月1日早上9點：交屋 ・2月1日早上9點：完稅 ・3月1日早上9點：租約到期",
                            assistant_name="小言", user_title="")
    assert "交屋" not in spoken and "清單在畫面上" in spoken
