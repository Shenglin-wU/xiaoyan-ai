"""What day a phrase names, and what is true of that day.

One resolver for the fixed-phrase route (direct_local_tasks) and for the calendar tool
the model calls. Before it, the model did calendar arithmetic in its head - 「下下週三」
came back as 10/21 when it was 10/14 - and a rule could only answer the phrasings it
had been written for. The model now reasons about what the person means and asks this
module for the facts.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Optional

TAIPEI = timezone(timedelta(hours=8))

# Gregorian days people count down to. 母親節 is the second Sunday of May.
FIXED_HOLIDAYS = {"聖誕節": (12, 25), "耶誕節": (12, 25), "聖誕": (12, 25), "耶誕": (12, 25),
                  "元旦": (1, 1), "跨年": (12, 31), "情人節": (2, 14), "國慶日": (10, 10),
                  "國慶": (10, 10), "雙十節": (10, 10), "雙十": (10, 10), "兒童節": (4, 4),
                  "勞動節": (5, 1), "父親節": (8, 8), "萬聖節": (10, 31), "光棍節": (11, 11),
                  "教師節": (9, 28), "和平紀念日": (2, 28)}
_LUNAR_ALIASES = {"過年": "春節", "新年": "春節", "農曆新年": "春節", "中秋節": "中秋",
                  "端午節": "端午", "元宵節": "元宵", "重陽節": "重陽", "中元節": "中元",
                  "七夕節": "七夕"}


def today() -> date:
    return datetime.now(TAIPEI).date()


def fixed_holiday(phrase: str, on: date) -> Optional[date]:
    """The next date of a named Gregorian holiday (today counts), or None."""
    name = (phrase or "").strip().removeprefix("今年").removeprefix("的")
    for year in (on.year, on.year + 1):
        if name == "母親節":
            may1 = date(year, 5, 1)
            when = may1 + timedelta(days=(6 - may1.weekday()) % 7 + 7)
        elif name in FIXED_HOLIDAYS:
            when = date(year, *FIXED_HOLIDAYS[name])
        else:
            return None
        if when >= on or phrase.startswith("今年"):
            return when
    return None


def lunar_festival(phrase: str, on: date) -> Optional[date]:
    from app.agent import lunar_calendar

    name = (phrase or "").strip().removeprefix("今年").removeprefix("的")
    name = _LUNAR_ALIASES.get(name, name)
    if name != "除夕" and name not in lunar_calendar.FESTIVALS:
        return None
    return lunar_calendar.next_festival(name, on)


# 「今年中秋」「2027年元旦」「明年3/14」: a holiday or a day in a named year. Without it
# the model asked for 「2026年中秋」, got nothing, and searched the web for a date.
# 民國 (Taiwan's own year count, 西元 - 1911) on forms, taxes and receipts: 「民國115年3月5日」,
# 「115年3月5日」 and 「115/3/5」 were 「算不出是哪一天」 (accuracy benchmark, 2026-11-09).
_YEAR_RE = re.compile(r"^(?:(今年|明年|去年|後年)|(?:西元)?\s*(\d{4})\s*年|(?:中華)?民國\s*(\d{1,3})\s*年|(\d{2,3})\s*年)"
                      r"\s*(?:的)?\s*(.+)$")
_SLASH_DATE_RE = re.compile(r"^(?:(?:中華)?民國\s*)?(\d{2,4})\s*[/.-]\s*(\d{1,2})\s*[/.-]\s*(\d{1,2})$")
_YEAR_ONLY_RE = re.compile(r"^(?:(?:中華)?民國\s*(\d{1,3})\s*年?|(?:西元)?\s*(\d{4})\s*年?)$")
ROC_OFFSET = 1911
_ZODIAC = "鼠牛虎兔龍蛇馬羊猴雞狗豬"
_YEAR_OFFSET = {"今年": 0, "明年": 1, "去年": -1, "後年": 2}
_MONTH_DAY_RE = re.compile(r"^(\d{1,2})\s*(?:/|月)\s*(\d{1,2})\s*(?:日|號)?$")
_WEEKEND_RE = re.compile(r"^(這個|這|本|下個|下|下下個|下下)?\s*(?:週末|周末)$")


def _in_year(name: str, year: int) -> Optional[date]:
    """A holiday, festival or month/day in one Gregorian year."""
    from app.agent import lunar_calendar

    md = _MONTH_DAY_RE.match(name)
    if md:
        try:
            return date(year, int(md.group(1)), int(md.group(2)))
        except ValueError:
            return None
    if name == "母親節":
        may1 = date(year, 5, 1)
        return may1 + timedelta(days=(6 - may1.weekday()) % 7 + 7)
    if name in FIXED_HOLIDAYS:
        return date(year, *FIXED_HOLIDAYS[name])
    lunar = _LUNAR_ALIASES.get(name, name)
    if lunar == "除夕" or lunar in lunar_calendar.FESTIVALS:
        for lunar_year in (year - 1, year):
            when = lunar_calendar.festival(lunar, lunar_year)
            if when is not None and when.year == year:
                return when
    return None


def _weekend(phrase: str, on: date) -> Optional[date]:
    """The Saturday a 週末 names; on a weekend day, 這週末 is the one under way."""
    m = _WEEKEND_RE.match(phrase)
    if not m:
        return None
    saturday = on + timedelta(days=(5 - on.weekday()) % 7)
    if on.weekday() == 6:                      # Sunday: this weekend began yesterday
        saturday = on - timedelta(days=1)
    ahead = {"下個": 1, "下": 1, "下下個": 2, "下下": 2}.get(m.group(1) or "", 0)
    return saturday + timedelta(days=7 * ahead)


def resolve(phrase: str, on: Optional[date] = None) -> Optional[date]:
    """The date a phrase names - 下下週三, 12/31, 3天後, 中秋, 聖誕節, 2027-01-01,
    今年中秋, 明年3/14, 這週末 - or None when the whole phrase is not a date."""
    from app.agent import one_off_time

    on = on or today()
    text = (phrase or "").strip()
    if not text:
        return None
    year = _YEAR_RE.match(text)
    if year:
        if year.group(1):
            y = on.year + _YEAR_OFFSET[year.group(1)]
        elif year.group(2):
            y = int(year.group(2))
        else:
            y = int(year.group(3) or year.group(4)) + ROC_OFFSET
        found = _in_year(year.group(5).strip(), y)
        if found is not None:
            return found
    slash = _SLASH_DATE_RE.match(text)
    if slash:
        y = int(slash.group(1))
        try:
            return date(y if y >= 1000 else y + ROC_OFFSET, int(slash.group(2)), int(slash.group(3)))
        except ValueError:
            return None
    weekend = _weekend(text, on)
    if weekend is not None:
        return weekend
    for finder in (fixed_holiday, lunar_festival):
        found = finder(text, on)
        if found is not None:
            return found
    try:
        found = date.fromisoformat(text)
        return found
    except ValueError:
        pass
    now = datetime(on.year, on.month, on.day, 12, 0, tzinfo=TAIPEI)
    day, words = one_off_time._day_start(text, now)
    if day is None or text.replace(" ", "") != words.replace(" ", ""):
        return None
    return day.date()


def year_facts(phrase: str) -> Optional[dict]:
    """「民國115年」「2026年」: a year by itself - its 西元 and 民國 numbers and its zodiac
    animal - or None when the phrase is not just a year."""
    m = _YEAR_ONLY_RE.match((phrase or "").strip())
    if not m:
        return None
    western = int(m.group(2)) if m.group(2) else int(m.group(1)) + ROC_OFFSET
    if not 1912 <= western <= 2200:
        return None
    return {"phrase": phrase.strip(), "western": western, "roc": western - ROC_OFFSET,
            "zodiac": _ZODIAC[(western - 4) % 12]}


def describe(day: date, on: Optional[date] = None) -> dict:
    """The facts of a day: date, weekday, days from today, lunar date."""
    from app.agent import lunar_calendar

    on = on or today()
    return {"date": day.isoformat(), "weekday": "星期" + "一二三四五六日"[day.weekday()],
            "days_from_today": (day - on).days, "lunar": lunar_calendar.describe(day) or None}
