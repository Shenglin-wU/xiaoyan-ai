"""calendar_info through the real executor: the model asks, the tool computes."""

from __future__ import annotations

from datetime import date, timedelta

from app.agent import calendar_facts, executor
from app.tools import manifest


def _run(args):
    return executor.run_tool("calendar_info", args, confirmed=False)


def test_days_are_resolved_described_and_counted():
    today = calendar_facts.today()
    r = _run({"days": ["3天後", "聖誕節", "下下週三"]})
    assert r.success and r.verified and "computed_locally" in r.verification_evidence
    by = {d["phrase"]: d for d in r.data["days"]}
    assert by["3天後"]["date"] == (today + timedelta(days=3)).isoformat()
    assert by["3天後"]["days_from_today"] == 3
    assert by["聖誕節"]["date"].endswith("-12-25")
    assert by["下下週三"]["weekday"] == "星期三" and by["下下週三"]["days_from_today"] > 7

    pair = _run({"days": ["2026-12-25", "2027-01-01"]})
    assert pair.data["days_between"] == 7
    assert pair.data["days"][0]["lunar"] == "農曆十一月十七"

    manifest.record([{"tool_name": "calendar_info",
                      "test_name": "test_days_are_resolved_described_and_counted", "passed": True}])


def test_what_is_not_a_date_is_said_so():
    r = _run({"days": ["我的生日"]})
    assert not r.success and r.error_type == "not_a_date" and "我的生日" in r.summary
    mixed = _run({"days": ["明天", "我的生日"]})
    assert mixed.success and mixed.data["not_a_date"] == ["我的生日"]
    assert date.fromisoformat(mixed.data["days"][0]["date"]) == calendar_facts.today() + timedelta(days=1)


def test_years_weekends_and_three_weeks_out():
    """The model asked for 「2026年中秋」 and 「這週末」, got nothing, and searched the web."""
    on = date(2026, 10, 4)                    # a Sunday
    r = calendar_facts.resolve
    assert r("2026年中秋", on) == date(2026, 9, 25) == r("今年中秋", on)
    assert r("明年中秋", on) == date(2027, 9, 15)
    assert r("2027年元旦", on) == date(2027, 1, 1)
    assert r("明年3/14", on) == date(2027, 3, 14)
    assert r("2026年除夕", on) == date(2026, 2, 16)
    assert r("這週末", on) == date(2026, 10, 3) and r("下週末", on) == date(2026, 10, 10)
    assert r("下下下週五", on) == date(2026, 10, 23)
    assert r("我的生日", on) is None

