"""The same job on several different days is noticed, wherever it was asked (2026-11-11).

`repetition` looks at the last sixty messages of one conversation. A report asked for on
three mornings, or on three Mondays, is never three times in sixty messages - and a
conversation started fresh has forgotten what came before it. Replayed over the owner's
own 579 stored requests the new rule notices three jobs, each really repeated, and no
control sentence (待機休息, 關閉麥克風, 檢查更新, 換一首歌 were asked on 3-5 days each).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agent import habits, progress, repetition
from app.db import database
from app.routines import store

TAIPEI = timezone(timedelta(hours=8))
# Far from today, so the thirty days before it hold only what a test puts there.
MON = datetime(2031, 3, 3, 9, 5, tzinfo=TAIPEI)            # a Monday


@pytest.fixture(autouse=True)
def _clean():
    database.set_setting(repetition._OFFERED_SETTING, [])
    repetition.clear_pending()
    made_before = {r["id"] for r in store.list_routines()}
    yield
    database.set_setting(repetition._OFFERED_SETTING, [])
    repetition.clear_pending()
    for r in store.list_routines():
        if r["id"] not in made_before:
            store.disable(r["id"])


def _say(conversation: str, text: str, when: datetime) -> None:
    from app.db.models import Message

    with database.get_session() as s:
        s.add(Message(conversation_id=conversation, role="user", content=text,
                      created_at=when.astimezone(timezone.utc)))
        s.commit()


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    """`day` days after the first Monday."""
    return MON.replace(hour=hour, minute=minute) + timedelta(days=day)


WEATHER = {"status": progress.DONE, "steps": [], "meta": {"reason": "weather_direct"}}


# ── the same job, or not ─────────────────────────────────────────────────

@pytest.mark.parametrize("a,b", [
    ("今天天氣如何", "今天天氣怎麼樣"),
    ("幫我打開YouTube播放工作音樂", "幫我開啟YouTube播放工作的音樂"),
    ("給我今天的房地產新聞", "幫我給我今天的房地產新聞吧"),
    ("幫我整理下載資料夾 C:\\Users\\me\\Downloads", "幫我整理下載資料夾"),
])
def test_the_same_job_said_again(a, b):
    assert habits.same_job(a, b)


@pytest.mark.parametrize("a,b", [
    ("幫我打開YouTube", "幫我關閉YouTube"),
    ("今天台北天氣如何", "幫我把這句翻成英文：今天天氣很好"),
    ("幫我去FB發文 主題是端午節", "我想在FB發文 主題就用最近的房地產新聞"),
    ("給我今天的房地產新聞", "給我今天的科技新聞"),
    ("幫我把 C:\\a\\剪影片 裡面的影片剪成精華", "幫我把 C:\\a\\剪影片 裡面的檔案按照類型整理好"),
])
def test_another_job_is_not_the_habit(a, b):
    assert not habits.same_job(a, b)


@pytest.mark.parametrize("text", [
    "待機休息", "幫我關閉你的麥克風", "檢查更新", "欸換一首歌", "有聽到嗎小言",
    "幫我把舊檔案刪掉", "幫我發布這篇文章", "明天早上九點提醒我開會",
])
def test_controls_and_outward_things_are_never_a_habit_to_offer(text):
    assert not habits.offerable(text)


# ── by the clock ─────────────────────────────────────────────────────────

def test_three_mornings_in_a_row_is_every_day_and_ready_before_the_ask():
    beat = habits.rhythm([_at(0, 9, 5), _at(1, 9, 20), _at(2, 8, 50)], now=_at(2, 8, 50))
    assert beat["kind"] == "daily"
    assert beat["time"] == "08:30", "the half hour at or before the earliest ask"
    assert beat["usual"] == "09:00"


def test_weekday_mornings_across_a_weekend_are_weekdays():
    asks = [_at(2, 9), _at(3, 9, 10), _at(4, 9, 5), _at(7, 9)]     # Wed Thu Fri, then Monday
    assert habits.rhythm(asks, now=_at(7, 9))["kind"] == "weekdays"


def test_three_mondays_is_every_monday():
    beat = habits.rhythm([_at(0, 10), _at(7, 10, 15), _at(14, 9, 50)], now=_at(14, 9, 50))
    assert (beat["kind"], beat["weekday"], beat["time"]) == ("weekly", 0, "09:30")


def test_the_same_hour_on_scattered_days_is_a_coincidence():
    assert habits.rhythm([_at(0, 9), _at(9, 9), _at(17, 9)], now=_at(17, 9)) is None


def test_all_over_the_day_is_no_rhythm():
    assert habits.rhythm([_at(0, 9), _at(1, 15), _at(2, 21)], now=_at(2, 21)) is None


def test_one_late_day_in_four_is_forgiven():
    asks = [_at(0, 9), _at(1, 9, 10), _at(2, 14, 30), _at(3, 9, 5)]
    assert habits.rhythm(asks, now=_at(3, 9, 5))["kind"] == "daily"


def test_only_the_first_ask_of_a_day_sets_its_time():
    asks = [_at(0, 9), _at(0, 16), _at(1, 9, 5), _at(1, 20), _at(2, 9)]
    assert habits.rhythm(asks, now=_at(2, 9))["kind"] == "daily"


def test_clock_words():
    assert habits.clock_zh("09:00") == "早上 9 點"
    assert habits.clock_zh("14:30") == "下午 2 點半"
    assert habits.clock_zh("20:15") == "晚上 8 點 15 分"


# ── noticed across conversations, offered once ───────────────────────────

def test_three_mornings_in_three_conversations_earn_the_routine_offer():
    _say("orb", "明天新竹竹北天氣如何", _at(0, 9, 5))
    _say("web-1", "明天新竹竹北天氣怎麼樣", _at(1, 9, 15))
    _say("routine-7", "明天新竹竹北天氣如何", _at(1, 9, 0))          # 小言's own run: not the owner
    now = _at(2, 9, 10)
    line, habit = habits.suggestion_for("after-fresh-start", dict(WEATHER),
                                        message="明天新竹竹北天氣如何", now=now)
    assert "你最近 3 天都在早上 9 點左右交代" in line and "每天早上 9 點先做好嗎" in line
    assert habit["routine"] == {"kind": "daily", "weekday": None, "time": "09:00"}
    again, _ = habits.suggestion_for("after-fresh-start", dict(WEATHER),
                                     message="明天新竹竹北天氣怎麼樣", now=now + timedelta(days=1))
    assert again == "", "offered once, however it is phrased next"


def test_two_days_is_not_a_habit():
    _say("orb", "給我今天的半導體新聞", _at(0, 9))
    line, _ = habits.suggestion_for("orb", {"status": progress.DONE, "steps": [],
                                            "meta": {"reason": "news_list"}},
                                    message="給我今天的半導體新聞", now=_at(1, 9))
    assert line == ""


def test_no_offer_over_a_routine_that_already_does_it():
    made = store.create_daily(title="晨間匯率", instruction="今天美金對台幣匯率多少", time_local="08:00")
    try:
        for day in range(2):
            _say("orb", "今天美金對台幣匯率多少", _at(day, 9))
        line, _ = habits.suggestion_for("orb", {"status": progress.DONE, "meta": {},
                                                "steps": [{"tool": "exchange_rate", "success": True}]},
                                        message="今天美金對台幣匯率多少", now=_at(2, 9))
        assert line == ""
    finally:
        store.disable(made["id"])


def test_a_job_with_real_steps_and_no_rhythm_earns_the_keep_it_offer():
    for day, hour in ((0, 9), (3, 16), (9, 21)):
        _say("orb", "幫我把這週的成交資料整理成 Excel 報表", _at(day, hour))
    worked = {"status": progress.DONE, "meta": {}, "steps": [
        {"tool": "file_search", "success": True}, {"tool": "create_spreadsheet", "success": True}]}
    line, habit = habits.suggestion_for("orb", worked, message="幫我把這週的成交資料整理成 Excel 報表",
                                        now=_at(12, 11))
    assert "4 天裡都交代過" in line and "記成一個技能" in line
    assert "routine" not in habit


def test_one_sentence_jobs_with_no_rhythm_earn_nothing():
    for day, hour in ((0, 9), (3, 16), (9, 21)):
        _say("orb", "幫我打開YouTube播放爵士鋼琴音樂", _at(day, hour))
    played = {"status": progress.DONE, "meta": {"reason": "youtube_play"},
              "steps": [{"tool": "browser_navigate", "success": True}]}
    assert habits.suggestion_for("orb", played, message="幫我打開YouTube播放爵士鋼琴音樂",
                                 now=_at(12, 11)) == ("", {})


def test_a_chat_with_no_tools_is_not_scheduled():
    for day in range(2):
        _say("orb", "跟我說一個冷笑話好不好", _at(day, 9))
    assert habits.suggestion_for("orb", {"status": progress.DONE, "steps": [], "meta": {}},
                                 message="跟我說一個冷笑話好不好", now=_at(2, 9)) == ("", {})


# ── the yes ──────────────────────────────────────────────────────────────

def test_the_yes_books_the_routine():
    booked = habits.book({"example": "明天新竹竹北天氣如何",
                          "routine": {"kind": "daily", "time": "08:30"}})
    assert booked["ok"] and "每天早上 8 點半" in booked["text"]
    row = booked["routines"][0]
    assert (row["schedule_type"], row["time_local"], row["instruction"]) == (
        "daily", "08:30", "明天新竹竹北天氣如何")
    # The name is short and said back whole: saying it is what stops the routine later.
    assert row["title"] == "明天新竹竹北天氣" and "「明天新竹竹北天氣 不用做了」" in booked["text"]
    long = habits.book({"example": "幫我把上週所有帶看客戶的回饋整理成一份給店長的重點摘要",
                        "routine": {"kind": "daily", "time": "09:00"}})
    assert len(long["routines"][0]["title"]) <= 14
    assert f"「{long['routines'][0]['title']} 不用做了」" in long["text"]


def test_the_clock_offer_comes_before_this_conversations_own_keep_it_offer(monkeypatch):
    """Three mornings in ONE conversation are also 「asked three times here」: the routine
    is what the owner would want, and it is offered - once."""
    from app.agent import router

    conv = "habit-order-conv"
    for day in range(2):
        _say(conv, "給我今天桃園的空氣品質", _at(day, 8, 40))
    _say(conv, "給我今天桃園的空氣品質", _at(2, 8, 45))
    monkeypatch.setattr(habits, "_now", lambda: _at(2, 8, 45))
    monkeypatch.setattr(router, "_ensure_handout_file", lambda *a, **k: None)
    env = router._with_conv({"status": progress.DONE, "friendly_message": "桃園今天空氣普通。",
                             "steps": [{"tool": "air_quality", "success": True}],
                             "confirmation": None, "context_update": {}, "meta": {}}, conv)
    assert env["meta"]["habit_offer"] == "routine"
    assert "每天早上 8 點半先做好嗎" in env["friendly_message"]
    assert "記成一個技能" not in env["friendly_message"]
    assert repetition.pending_offer(conv)["routine"]["time"] == "08:30"


def test_weekdays_book_monday_to_friday_and_weekly_books_its_day():
    week = habits.book({"example": "幫我整理昨天的成交新聞", "routine": {"kind": "weekdays", "time": "09:00"}})
    assert sorted(r["schedule_day"] for r in week["routines"]) == [0, 1, 2, 3, 4]
    monday = habits.book({"example": "幫我做本週帶看行程表", "routine": {"kind": "weekly", "weekday": 0,
                                                                "time": "10:00"}})
    assert monday["routines"][0]["schedule_type"] == "weekly" and "每週一早上 10 點" in monday["text"]


def test_a_broken_offer_books_nothing():
    assert habits.book({"example": "", "routine": {"kind": "daily", "time": "09:00"}})["ok"] is False
    assert habits.book({"example": "今天天氣", "routine": {"kind": "daily", "time": "nine"}})["ok"] is False


def test_the_router_turns_the_yes_into_the_routine(monkeypatch):
    from app.agent import router

    monkeypatch.setattr(router, "_save_message", lambda *a, **k: None)
    conv = "habit-yes-conv"            # a conversation with nothing stored in it
    pending = {"example": "明天新竹竹北天氣如何", "key": "days:x",
               "routine": {"kind": "daily", "weekday": None, "time": "08:30"}}
    repetition.remember_pending(conv, pending)
    assert router._resolve_repetition_offer("好想睡覺", conv) is None, "only a plain yes or no answers it"
    # ...and the offer is answered by the very next thing said, or not at all: a 「好」 to
    # some later question must not book a routine (review, 2026-11-11).
    assert repetition.pending_offer(conv) == {}
    assert router._resolve_repetition_offer("好", conv) is None
    repetition.remember_pending(conv, pending)
    out = router._resolve_repetition_offer("好", conv)
    assert out["meta"]["reason"] == "habit_routine_booked"
    assert "每天早上 8 點半" in out["friendly_message"]
    assert any(r["instruction"] == "明天新竹竹北天氣如何" and r["time_local"] == "08:30"
               for r in store.list_routines())
    assert repetition.pending_offer(conv) == {}

    repetition.remember_pending(conv, pending)
    no = router._resolve_repetition_offer("不用", conv)
    assert no["meta"]["reason"] == "repetition_offer_declined"


def test_the_stop_phrase_the_reply_teaches_reaches_the_routine_route():
    """Live, 2026-11-11: 「明天新竹竹北天氣如何 不用做了」 - what the booking reply says to
    say - was answered with tomorrow's weather, and then offered as a skill."""
    from app.agent import task_complexity

    said = "明天新竹竹北天氣如何 不用做了"
    assert task_complexity.classify(said).reason == "weather", "no such routine: an odd weather question"
    made = store.create_daily(title="明天新竹竹北天氣如何", instruction="明天新竹竹北天氣如何", time_local="09:30")
    try:
        assert task_complexity.classify(said).reason == "schedule_requested"
        assert task_complexity.classify("明天新竹竹北天氣如何").reason == "weather", "asking it is still asking"
    finally:
        store.disable(made["id"])
    assert not repetition._is_offerable(said) and not habits.offerable(said)


def test_tools_for_the_usual_come_without_asking():
    from app.agent import tool_selection

    assert tool_selection._WORD_EVIDENCE["desktop"].search("打開我常用的那個資料夾")
    assert tool_selection._WORD_EVIDENCE["learned"].search("把常用紀錄裡的 youtube 忘掉")
    assert tool_selection._WORD_EVIDENCE["learned"].search("我最常用什麼程式")
    assert not tool_selection._WORD_EVIDENCE["learned"].search("幫我打開下載資料夾")


def test_usual_hours_need_enough_days_to_say_anything():
    few = [{"text": "幫我查天氣", "at": _at(0, 9)}] * 40
    assert habits.usual_hours(said=few) == ""
    many = [{"text": "幫我查天氣", "at": _at(day, hour)} for day in range(6) for hour in (9, 10, 11, 14, 15, 18)]
    assert habits.usual_hours(said=many) == "早上 9 點到晚上 7 點"


# ---- what the independent review found (2026-11-11) ------------------------------------

@pytest.mark.parametrize("said", [
    "幫我在脆發一篇今日新聞 科技業的", "幫我PO一篇房地產貼文到FB", "幫我寄一封信給老闆說明天請假",
    "用LINE跟媽媽說我晚點到", "幫我上傳影片到YouTube", "幫我買一張明天早上到台北的高鐵票",
])
def test_a_job_that_leaves_the_computer_is_never_offered_as_a_standing_arrangement(said):
    """A booked routine posts without asking again: three mornings of a Threads post
    answered 「好」 would have become a post every day at ten."""
    assert not habits.offerable(said)


@pytest.mark.parametrize("said", ["幫我查今天的房地產新聞", "明天新竹竹北天氣如何", "幫我整理本週的成交資料做成報表"])
def test_a_job_that_stays_here_still_is(said):
    assert habits.offerable(said)


def test_monday_wednesday_friday_is_not_every_day():
    tz = habits._TAIPEI
    asks = [datetime(2026, 11, d, 9, 0, tzinfo=tz) for d in (2, 4, 6)]       # Mon, Wed, Fri
    assert habits.rhythm(asks, now=datetime(2026, 11, 6, 9, 5, tzinfo=tz)) is None
    asks = [datetime(2026, 11, d, 9, 0, tzinfo=tz) for d in (3, 4, 5)]       # three mornings running
    assert habits.rhythm(asks, now=datetime(2026, 11, 5, 9, 5, tzinfo=tz))["kind"] == "daily"
    asks = [datetime(2026, 11, d, 9, 0, tzinfo=tz) for d in (5, 6, 9)]       # Thu, Fri, Mon
    assert habits.rhythm(asks, now=datetime(2026, 11, 9, 9, 5, tzinfo=tz))["kind"] == "weekdays"


def test_eleven_is_still_morning():
    assert habits.clock_zh("11:00") == "早上 11 點"
    assert habits.clock_zh("12:30") == "中午 12 點半"


def test_one_job_is_offered_once_whichever_noticer_said_it():
    said = "幫我整理本週的成交資料做成報表"
    assert not habits.was_offered(said)
    habits.mark_offered(said)                        # the conversation's own keep-it offer was made
    assert habits.was_offered("整理這週的成交資料，做成報表")   # ...in other words too
