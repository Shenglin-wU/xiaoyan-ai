"""Review round: a word inside a sentence is not the command it spells.

Each sentence below was reproduced by a reviewer: a schedule word booked a daily
job, a quoted 打開麥克風 turned the mic on, 不要把音樂關掉 pressed pause, 安靜的
咖啡廳 put 小言 on standby, and so on. All checks are pure classifiers: nothing
here touches the network, a key, a browser or the user's folders.
"""
from __future__ import annotations

import pytest

from app.agent import (local_file_intent, media_control, product_version_intent,
                       routine_intent, standby_intent, voice_control_intent)
from app.agent.skills import youtube_play


# ── 3. a schedule word is not a standing order ────────────────────────────────

@pytest.mark.parametrize("message", [
    "幫我寫一段每天提醒員工打卡的公告",
    "我每天早上八點都會幫我女兒整理書包",
    "我媽每天早上都提醒我吃早餐",
])
def test_writing_or_describing_a_schedule_books_nothing(message):
    assert not str(routine_intent.classify(message).get("kind") or "").startswith("create"), message


@pytest.mark.parametrize("message", [
    "每天早上八點提醒我吃藥", "我每天八點要吃藥，提醒我", "每天提醒我寫信給媽媽",
    "每天早上幫我整理收件匣",
])
def test_a_real_request_is_still_booked(message):
    assert routine_intent.classify(message)["kind"] == "create_daily", message


# ── 11. 記住…是 is a fact, not a reminder ─────────────────────────────────────

def test_remembering_a_birthday_is_not_a_reminder():
    decision = routine_intent.classify("幫我記住我老婆生日是 3 月 15 日")
    assert decision["kind"] is None
    assert decision["reason"] == "memory_statement_not_a_reminder"


def test_asking_to_be_reminded_of_it_still_is():
    # A date ten days out: 「3 月 15 日」 failed on March 15 itself, once its default
    # hour had passed - the sentence was right, the calendar was not.
    from datetime import date, timedelta

    day = date.today() + timedelta(days=10)
    message = f"{day.month} 月 {day.day} 日提醒我老婆生日"
    assert routine_intent.classify(message)["kind"] == "create_once"


# ── 14. a question about the feature is not a request ─────────────────────────

def test_asking_how_reminders_work_is_a_question():
    decision = routine_intent.classify("提醒功能怎麼用")
    assert decision["kind"] is None
    # vague_time is what made the router ask 「大概多久之後？」 and wait for a time.
    assert decision["reason"] == "question_about_the_feature"


# ── 6. a file name is local, never a Google search ────────────────────────────

@pytest.mark.parametrize("message,query", [
    ("幫我找報價單.xlsx", "報價單.xlsx"),
    ("幫我找我的履歷", "履歷"),
    ("幫我找我上次存的報價單", "報價單"),
    ("找一下報價單.docx", "報價單.docx"),
])
def test_a_file_request_is_a_local_search(message, query):
    parsed = local_file_intent.parse(message)
    assert parsed.matched and parsed.query == query, message


def test_the_web_route_stands_down_for_a_file_name(monkeypatch):
    from app.agent import direct_local_tasks

    opened = []
    monkeypatch.setattr(direct_local_tasks, "_navigate", lambda url, **k: opened.append(url))
    for message in ("幫我找報價單.xlsx", "幫我找我的履歷", "幫我找我上次存的報價單",
                    "找一下報價單.docx"):
        assert direct_local_tasks._search_web(message) is None, message
    assert opened == []


def test_an_ordinary_web_find_is_unchanged():
    assert not local_file_intent.parse("幫我找台北好吃的餐廳").matched


# ── 8. a switch inside quoted or transformed text is content ──────────────────

@pytest.mark.parametrize("message", [
    "使用說明寫成：步驟一，打開麥克風，步驟二，說出指令",
    "幫我翻成英文，關掉麥克風",
])
def test_a_mic_switch_inside_content_is_not_a_command(message):
    assert voice_control_intent.answer(message) is None
    assert voice_control_intent.find_clause(message) == (None, "")


def test_a_mic_switch_clause_is_still_found():
    assert voice_control_intent.find_clause("幫我關閉語音常駐 然後查天氣") == (
        voice_control_intent.DISABLE, "查天氣")


# ── 9. negations and questions are not playback commands ──────────────────────

@pytest.mark.parametrize("message", [
    "不要把音樂關掉", "上一首歌叫什麼名字", "下一首是什麼歌", "不用換首",
])
def test_a_negation_or_question_presses_no_media_key(message):
    assert media_control.parse(message) is None, message


@pytest.mark.parametrize("message,action", [
    ("把音樂關掉", media_control.PAUSE), ("換一首", media_control.NEXT),
    ("可以換一首嗎", media_control.NEXT), ("上一首", media_control.PREVIOUS),
])
def test_playback_commands_still_work(message, action):
    assert media_control.parse(message)["action"] == action


# ── 10. standby needs the whole sentence to be the command ────────────────────

@pytest.mark.parametrize("message", [
    "安靜的咖啡廳推薦", "休息時間到了嗎", "晚安的英文怎麼說", "午休休息多久比較好",
])
def test_a_sentence_containing_a_standby_word_is_not_standby(message):
    assert not standby_intent.is_standby(message), message


@pytest.mark.parametrize("message", ["小言，待機", "你先休息吧", "進入待機狀態", "晚安"])
def test_standby_commands_still_work(message):
    assert standby_intent.is_standby(message), message


# ── 12. 版本 is 小言's version only when 小言 is the subject ─────────────────────

@pytest.mark.parametrize("message", [
    "Python 最新版本是多少", "新版本的 iPhone 什麼時候出", "Excel 版本太舊怎麼辦",
    "這份合約是第幾版本",
])
def test_another_things_version_is_not_answered_as_xiaoyans(message):
    assert product_version_intent.answer(message) is None, message


@pytest.mark.parametrize("message", ["小言版本號是多少？", "你現在是什麼版本", "你是哪個版本"])
def test_xiaoyans_own_version_is_still_answered(message):
    assert product_version_intent.answer(message) is not None, message


# ── 13. 播 must be the verb ─────────────────────────────────────────────────────

@pytest.mark.parametrize("message", ["播放器壞了怎麼辦", "播客推薦幾個", "播放清單怎麼建立"])
def test_a_noun_starting_with_bo_is_not_a_play_request(message):
    assert youtube_play.build_target(message) is None, message


def test_a_play_request_still_is():
    assert youtube_play.build_target("播放周杰倫的稻香")["query"] == "周杰倫的稻香"
