from __future__ import annotations

from app.agent import routine_intent as RI


def test_morning_briefing_phrasings_create_daily():
    for msg, hhmm in [
        ("每天早上8點提醒我看天氣", "08:00"),
        ("每天早上八點跟我說房市新聞", "08:00"),
        ("每天晚上9點半幫我整理行程", "21:30"),
        ("每天中午播報今天重要新聞", "12:00"),
        ("每天十一點提醒我吃藥", "11:00"),
    ]:
        r = RI.classify(msg)
        assert r["kind"] == "create_daily", msg
        assert r["time_local"] == hhmm, (msg, r["time_local"])
        assert r["auto_run_allowed"] is True
        assert r["requires_confirmation"] is False


def test_risky_word_still_creates_scheduler_without_scheduler_confirmation():
    r = RI.classify("每天早上7點提醒我送出例行報告")

    assert r["kind"] == "create_daily"
    assert r["auto_run_allowed"] is True
    assert r["requires_confirmation"] is False


def test_non_routine_not_matched():
    for msg in ["每天都很忙", "幫我查一下房市", "早上8點了"]:
        assert RI.classify(msg)["kind"] is None, msg


def test_cancel_briefing_disables():
    r = RI.classify("取消房市新聞例行任務")
    assert r["kind"] == "disable"
    assert "房市新聞" in r["query"]


def test_zh_numeral_hours():
    assert RI._zh_num("八") == 8
    assert RI._zh_num("十") == 10
    assert RI._zh_num("十一") == 11
    assert RI._zh_num("二十一") == 21
    assert RI._zh_num("9") == 9
    assert RI._zh_num("週") is None


def test_list_query_detection():
    for m in ["我有哪些例行任務", "列出目前排程", "看一下提醒任務", "顯示定時任務清單"]:
        assert RI.classify(m)["kind"] == "list", m
    assert RI.classify("每天早上8點提醒我看天氣")["kind"] == "create_daily"
    assert RI.classify("取消晨報")["kind"] == "disable"
    assert RI.classify("幫我查今天房地產新聞")["kind"] is None
