"""The Chinese lunar calendar, offline, 2020-2040.

「今天是農曆幾號」 took four web searches and 11 s, and once the answer was reasoned
out from another day's entry (「9月12日是八月初二，由此推算…」). A date is not
research. The table is every lunar month's first day, generated once with the
lunar_python library (MIT) and checked against dates that are not in doubt: Lunar
New Year 2020-01-25 / 2025-01-29 / 2026-02-17 / 2027-02-06, the leap second month
of 2023, the leap sixth month of 2025, 中秋 2026-09-25. Outside the table the
answer is None - never a guess.
"""

from __future__ import annotations

import bisect
from datetime import date, timedelta
from typing import Optional

# (first Gregorian day of the lunar month, lunar year, month, is_leap_month)
_MONTH_STARTS: tuple[tuple[str, int, int, bool], ...] = (
    ("2020-01-25", 2020, 1, False),
    ("2020-02-23", 2020, 2, False),
    ("2020-03-24", 2020, 3, False),
    ("2020-04-23", 2020, 4, False),
    ("2020-05-23", 2020, 4, True),
    ("2020-06-21", 2020, 5, False),
    ("2020-07-21", 2020, 6, False),
    ("2020-08-19", 2020, 7, False),
    ("2020-09-17", 2020, 8, False),
    ("2020-10-17", 2020, 9, False),
    ("2020-11-15", 2020, 10, False),
    ("2020-12-15", 2020, 11, False),
    ("2021-01-13", 2020, 12, False),
    ("2021-02-12", 2021, 1, False),
    ("2021-03-13", 2021, 2, False),
    ("2021-04-12", 2021, 3, False),
    ("2021-05-12", 2021, 4, False),
    ("2021-06-10", 2021, 5, False),
    ("2021-07-10", 2021, 6, False),
    ("2021-08-08", 2021, 7, False),
    ("2021-09-07", 2021, 8, False),
    ("2021-10-06", 2021, 9, False),
    ("2021-11-05", 2021, 10, False),
    ("2021-12-04", 2021, 11, False),
    ("2022-01-03", 2021, 12, False),
    ("2022-02-01", 2022, 1, False),
    ("2022-03-03", 2022, 2, False),
    ("2022-04-01", 2022, 3, False),
    ("2022-05-01", 2022, 4, False),
    ("2022-05-30", 2022, 5, False),
    ("2022-06-29", 2022, 6, False),
    ("2022-07-29", 2022, 7, False),
    ("2022-08-27", 2022, 8, False),
    ("2022-09-26", 2022, 9, False),
    ("2022-10-25", 2022, 10, False),
    ("2022-11-24", 2022, 11, False),
    ("2022-12-23", 2022, 12, False),
    ("2023-01-22", 2023, 1, False),
    ("2023-02-20", 2023, 2, False),
    ("2023-03-22", 2023, 2, True),
    ("2023-04-20", 2023, 3, False),
    ("2023-05-19", 2023, 4, False),
    ("2023-06-18", 2023, 5, False),
    ("2023-07-18", 2023, 6, False),
    ("2023-08-16", 2023, 7, False),
    ("2023-09-15", 2023, 8, False),
    ("2023-10-15", 2023, 9, False),
    ("2023-11-13", 2023, 10, False),
    ("2023-12-13", 2023, 11, False),
    ("2024-01-11", 2023, 12, False),
    ("2024-02-10", 2024, 1, False),
    ("2024-03-10", 2024, 2, False),
    ("2024-04-09", 2024, 3, False),
    ("2024-05-08", 2024, 4, False),
    ("2024-06-06", 2024, 5, False),
    ("2024-07-06", 2024, 6, False),
    ("2024-08-04", 2024, 7, False),
    ("2024-09-03", 2024, 8, False),
    ("2024-10-03", 2024, 9, False),
    ("2024-11-01", 2024, 10, False),
    ("2024-12-01", 2024, 11, False),
    ("2024-12-31", 2024, 12, False),
    ("2025-01-29", 2025, 1, False),
    ("2025-02-28", 2025, 2, False),
    ("2025-03-29", 2025, 3, False),
    ("2025-04-28", 2025, 4, False),
    ("2025-05-27", 2025, 5, False),
    ("2025-06-25", 2025, 6, False),
    ("2025-07-25", 2025, 6, True),
    ("2025-08-23", 2025, 7, False),
    ("2025-09-22", 2025, 8, False),
    ("2025-10-21", 2025, 9, False),
    ("2025-11-20", 2025, 10, False),
    ("2025-12-20", 2025, 11, False),
    ("2026-01-19", 2025, 12, False),
    ("2026-02-17", 2026, 1, False),
    ("2026-03-19", 2026, 2, False),
    ("2026-04-17", 2026, 3, False),
    ("2026-05-17", 2026, 4, False),
    ("2026-06-15", 2026, 5, False),
    ("2026-07-14", 2026, 6, False),
    ("2026-08-13", 2026, 7, False),
    ("2026-09-11", 2026, 8, False),
    ("2026-10-10", 2026, 9, False),
    ("2026-11-09", 2026, 10, False),
    ("2026-12-09", 2026, 11, False),
    ("2027-01-08", 2026, 12, False),
    ("2027-02-06", 2027, 1, False),
    ("2027-03-08", 2027, 2, False),
    ("2027-04-07", 2027, 3, False),
    ("2027-05-06", 2027, 4, False),
    ("2027-06-05", 2027, 5, False),
    ("2027-07-04", 2027, 6, False),
    ("2027-08-02", 2027, 7, False),
    ("2027-09-01", 2027, 8, False),
    ("2027-09-30", 2027, 9, False),
    ("2027-10-29", 2027, 10, False),
    ("2027-11-28", 2027, 11, False),
    ("2027-12-28", 2027, 12, False),
    ("2028-01-26", 2028, 1, False),
    ("2028-02-25", 2028, 2, False),
    ("2028-03-26", 2028, 3, False),
    ("2028-04-25", 2028, 4, False),
    ("2028-05-24", 2028, 5, False),
    ("2028-06-23", 2028, 5, True),
    ("2028-07-22", 2028, 6, False),
    ("2028-08-20", 2028, 7, False),
    ("2028-09-19", 2028, 8, False),
    ("2028-10-18", 2028, 9, False),
    ("2028-11-16", 2028, 10, False),
    ("2028-12-16", 2028, 11, False),
    ("2029-01-15", 2028, 12, False),
    ("2029-02-13", 2029, 1, False),
    ("2029-03-15", 2029, 2, False),
    ("2029-04-14", 2029, 3, False),
    ("2029-05-13", 2029, 4, False),
    ("2029-06-12", 2029, 5, False),
    ("2029-07-11", 2029, 6, False),
    ("2029-08-10", 2029, 7, False),
    ("2029-09-08", 2029, 8, False),
    ("2029-10-08", 2029, 9, False),
    ("2029-11-06", 2029, 10, False),
    ("2029-12-05", 2029, 11, False),
    ("2030-01-04", 2029, 12, False),
    ("2030-02-03", 2030, 1, False),
    ("2030-03-04", 2030, 2, False),
    ("2030-04-03", 2030, 3, False),
    ("2030-05-02", 2030, 4, False),
    ("2030-06-01", 2030, 5, False),
    ("2030-07-01", 2030, 6, False),
    ("2030-07-30", 2030, 7, False),
    ("2030-08-29", 2030, 8, False),
    ("2030-09-27", 2030, 9, False),
    ("2030-10-27", 2030, 10, False),
    ("2030-11-25", 2030, 11, False),
    ("2030-12-25", 2030, 12, False),
    ("2031-01-23", 2031, 1, False),
    ("2031-02-21", 2031, 2, False),
    ("2031-03-23", 2031, 3, False),
    ("2031-04-22", 2031, 3, True),
    ("2031-05-21", 2031, 4, False),
    ("2031-06-20", 2031, 5, False),
    ("2031-07-19", 2031, 6, False),
    ("2031-08-18", 2031, 7, False),
    ("2031-09-17", 2031, 8, False),
    ("2031-10-16", 2031, 9, False),
    ("2031-11-15", 2031, 10, False),
    ("2031-12-14", 2031, 11, False),
    ("2032-01-13", 2031, 12, False),
    ("2032-02-11", 2032, 1, False),
    ("2032-03-12", 2032, 2, False),
    ("2032-04-10", 2032, 3, False),
    ("2032-05-09", 2032, 4, False),
    ("2032-06-08", 2032, 5, False),
    ("2032-07-07", 2032, 6, False),
    ("2032-08-06", 2032, 7, False),
    ("2032-09-05", 2032, 8, False),
    ("2032-10-04", 2032, 9, False),
    ("2032-11-03", 2032, 10, False),
    ("2032-12-03", 2032, 11, False),
    ("2033-01-01", 2032, 12, False),
    ("2033-01-31", 2033, 1, False),
    ("2033-03-01", 2033, 2, False),
    ("2033-03-31", 2033, 3, False),
    ("2033-04-29", 2033, 4, False),
    ("2033-05-28", 2033, 5, False),
    ("2033-06-27", 2033, 6, False),
    ("2033-07-26", 2033, 7, False),
    ("2033-08-25", 2033, 8, False),
    ("2033-09-23", 2033, 9, False),
    ("2033-10-23", 2033, 10, False),
    ("2033-11-22", 2033, 11, False),
    ("2033-12-22", 2033, 11, True),
    ("2034-01-20", 2033, 12, False),
    ("2034-02-19", 2034, 1, False),
    ("2034-03-20", 2034, 2, False),
    ("2034-04-19", 2034, 3, False),
    ("2034-05-18", 2034, 4, False),
    ("2034-06-16", 2034, 5, False),
    ("2034-07-16", 2034, 6, False),
    ("2034-08-14", 2034, 7, False),
    ("2034-09-13", 2034, 8, False),
    ("2034-10-12", 2034, 9, False),
    ("2034-11-11", 2034, 10, False),
    ("2034-12-11", 2034, 11, False),
    ("2035-01-09", 2034, 12, False),
    ("2035-02-08", 2035, 1, False),
    ("2035-03-10", 2035, 2, False),
    ("2035-04-08", 2035, 3, False),
    ("2035-05-08", 2035, 4, False),
    ("2035-06-06", 2035, 5, False),
    ("2035-07-05", 2035, 6, False),
    ("2035-08-04", 2035, 7, False),
    ("2035-09-02", 2035, 8, False),
    ("2035-10-01", 2035, 9, False),
    ("2035-10-31", 2035, 10, False),
    ("2035-11-30", 2035, 11, False),
    ("2035-12-29", 2035, 12, False),
    ("2036-01-28", 2036, 1, False),
    ("2036-02-27", 2036, 2, False),
    ("2036-03-28", 2036, 3, False),
    ("2036-04-26", 2036, 4, False),
    ("2036-05-26", 2036, 5, False),
    ("2036-06-24", 2036, 6, False),
    ("2036-07-23", 2036, 6, True),
    ("2036-08-22", 2036, 7, False),
    ("2036-09-20", 2036, 8, False),
    ("2036-10-19", 2036, 9, False),
    ("2036-11-18", 2036, 10, False),
    ("2036-12-17", 2036, 11, False),
    ("2037-01-16", 2036, 12, False),
    ("2037-02-15", 2037, 1, False),
    ("2037-03-17", 2037, 2, False),
    ("2037-04-16", 2037, 3, False),
    ("2037-05-15", 2037, 4, False),
    ("2037-06-14", 2037, 5, False),
    ("2037-07-13", 2037, 6, False),
    ("2037-08-11", 2037, 7, False),
    ("2037-09-10", 2037, 8, False),
    ("2037-10-09", 2037, 9, False),
    ("2037-11-07", 2037, 10, False),
    ("2037-12-07", 2037, 11, False),
    ("2038-01-05", 2037, 12, False),
    ("2038-02-04", 2038, 1, False),
    ("2038-03-06", 2038, 2, False),
    ("2038-04-05", 2038, 3, False),
    ("2038-05-04", 2038, 4, False),
    ("2038-06-03", 2038, 5, False),
    ("2038-07-02", 2038, 6, False),
    ("2038-08-01", 2038, 7, False),
    ("2038-08-30", 2038, 8, False),
    ("2038-09-29", 2038, 9, False),
    ("2038-10-28", 2038, 10, False),
    ("2038-11-26", 2038, 11, False),
    ("2038-12-26", 2038, 12, False),
    ("2039-01-24", 2039, 1, False),
    ("2039-02-23", 2039, 2, False),
    ("2039-03-25", 2039, 3, False),
    ("2039-04-23", 2039, 4, False),
    ("2039-05-23", 2039, 5, False),
    ("2039-06-22", 2039, 5, True),
    ("2039-07-21", 2039, 6, False),
    ("2039-08-20", 2039, 7, False),
    ("2039-09-18", 2039, 8, False),
    ("2039-10-18", 2039, 9, False),
    ("2039-11-16", 2039, 10, False),
    ("2039-12-16", 2039, 11, False),
    ("2040-01-14", 2039, 12, False),
    ("2040-02-12", 2040, 1, False),
    ("2040-03-13", 2040, 2, False),
    ("2040-04-11", 2040, 3, False),
    ("2040-05-11", 2040, 4, False),
    ("2040-06-10", 2040, 5, False),
    ("2040-07-09", 2040, 6, False),
    ("2040-08-08", 2040, 7, False),
    ("2040-09-06", 2040, 8, False),
    ("2040-10-06", 2040, 9, False),
    ("2040-11-05", 2040, 10, False),
    ("2040-12-04", 2040, 11, False),
    ("2041-01-03", 2040, 12, False),
    ("2041-02-01", 2041, 1, False),
)
_STARTS = [date.fromisoformat(row[0]) for row in _MONTH_STARTS]

_MONTH_NAMES = ("正", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二")
_DAY_TENS = ("初", "十", "廿", "三十")
_DIGITS = ("", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十")

# Festivals on the lunar calendar: name -> (month, day). 除夕 is handled on its own
# (the last day of the twelfth month is the 29th or the 30th).
FESTIVALS = {"春節": (1, 1), "過年": (1, 1), "新年": (1, 1), "元宵": (1, 15),
             "端午": (5, 5), "七夕": (7, 7), "中元": (7, 15), "中秋": (8, 15),
             "重陽": (9, 9)}


def to_lunar(day: date) -> Optional[tuple[int, int, int, bool]]:
    """(lunar year, month, day, is_leap_month), or None outside 2020-2040."""
    i = bisect.bisect_right(_STARTS, day) - 1
    if i < 0 or i >= len(_STARTS) - 1:
        return None
    _, year, month, leap = _MONTH_STARTS[i]
    return year, month, (day - _STARTS[i]).days + 1, leap


def day_name(n: int) -> str:
    if n == 10:
        return "初十"
    if n == 20:
        return "二十"
    if n == 30:
        return "三十"
    return _DAY_TENS[n // 10] + _DIGITS[n % 10]


def describe(day: date) -> str:
    """「農曆八月十六」 / 「農曆閏六月初一」, or '' outside the table."""
    lunar = to_lunar(day)
    if lunar is None:
        return ""
    _, month, d, leap = lunar
    return f"農曆{'閏' if leap else ''}{_MONTH_NAMES[month - 1]}月{day_name(d)}"


def _gregorian(year: int, month: int, d: int) -> Optional[date]:
    for i, (_, y, m, leap) in enumerate(_MONTH_STARTS):
        if y == year and m == month and not leap:
            return _STARTS[i] + timedelta(days=d - 1)
    return None


def festival(name: str, lunar_year: int) -> Optional[date]:
    """The Gregorian date of a festival in the given lunar year."""
    if name == "除夕":
        new_year = _gregorian(lunar_year + 1, 1, 1)
        return new_year - timedelta(days=1) if new_year else None
    month_day = FESTIVALS.get(name)
    return _gregorian(lunar_year, *month_day) if month_day else None


def next_festival(name: str, today: date) -> Optional[date]:
    """The festival's next date on or after today."""
    lunar = to_lunar(today)
    if lunar is None:
        return None
    for year in (lunar[0] - 1, lunar[0], lunar[0] + 1):
        when = festival(name, year)
        if when is not None and when >= today:
            return when
    return None
