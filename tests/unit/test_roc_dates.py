"""民國 dates, as Taiwan's forms, taxes and receipts write them.

「民國 115 年是西元幾年？」 came back from the date tool as 「算不出是哪一天」, and so did
「民國115年1月1日」, 「115年3月5日」 and 「115/3/5」 (accuracy benchmark, 2026-11-09).
"""

from __future__ import annotations

from datetime import date

import pytest

from app.agent import calendar_facts, executor

ON = date(2026, 11, 9)


@pytest.mark.parametrize("phrase,expected", [
    ("民國115年1月1日", date(2026, 1, 1)), ("中華民國115年3月5日", date(2026, 3, 5)),
    ("115年3月5日", date(2026, 3, 5)), ("115/3/5", date(2026, 3, 5)), ("民國115/12/31", date(2026, 12, 31)),
    ("2026/3/5", date(2026, 3, 5)), ("西元2027年1月1日", date(2027, 1, 1)), ("民國115年中秋", date(2026, 9, 25)),
    ("2026年12月1日", date(2026, 12, 1)),
])
def test_a_roc_or_western_date_is_a_day(phrase, expected):
    assert calendar_facts.resolve(phrase, ON) == expected


def test_an_impossible_date_is_not_a_day():
    assert calendar_facts.resolve("115/2/30", ON) is None


@pytest.mark.parametrize("phrase,western,roc,zodiac", [
    ("民國115年", 2026, 115, "馬"), ("2026年", 2026, 115, "馬"), ("西元2024年", 2024, 113, "龍"), ("民國100", 2011, 100, "兔"),
])
def test_a_year_by_itself_is_converted(phrase, western, roc, zodiac):
    y = calendar_facts.year_facts(phrase)
    assert (y["western"], y["roc"], y["zodiac"]) == (western, roc, zodiac)


def test_the_date_tool_answers_a_year_question():
    r = executor.run_tool("calendar_info", {"days": ["民國115年"]}, confirmed=False)
    assert r.success and "西元 2026 年" in r.summary and r.data["answer_ready"]
