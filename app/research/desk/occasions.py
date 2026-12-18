"""Days people talk about - from tables on this computer, no network.

Fixed solar dates, Mother's Day (the second Sunday of May), and the lunar festivals from
app/agent/lunar_calendar (its own table, checked against known dates). Days off and
make-up workdays come from the government's calendar elsewhere (tw_calendar, which reads
data.gov.tw); this list does not need it, because a topic only needs the day itself.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

_SOLAR = ((1, 1, "元旦"), (2, 14, "情人節"), (2, 28, "和平紀念日"), (3, 8, "婦女節"), (3, 12, "植樹節"),
          (4, 4, "兒童節"), (4, 22, "世界地球日"), (5, 1, "勞動節"), (8, 8, "父親節"), (9, 28, "教師節"),
          (10, 10, "國慶日"), (10, 31, "萬聖節"), (12, 25, "聖誕節"))
_LUNAR = ("除夕", "春節", "元宵", "端午", "七夕", "中秋", "重陽")


def _mothers_day(year: int) -> date:
    first = date(year, 5, 1)
    first_sunday = first + timedelta(days=(6 - first.weekday()) % 7)
    return first_sunday + timedelta(days=7)


def on_year(year: int) -> list[dict[str, Any]]:
    from app.agent import lunar_calendar

    out = [{"name": n, "date": date(year, m, d)} for m, d, n in _SOLAR]
    out.append({"name": "母親節", "date": _mothers_day(year)})
    for name in _LUNAR:
        for lunar_year in (year - 1, year):
            when = lunar_calendar.festival(name, lunar_year)
            if when is not None and when.year == year:
                out.append({"name": name, "date": when})
    return sorted(out, key=lambda o: o["date"])


def upcoming(today: date, *, within_days: int = 10) -> list[dict[str, Any]]:
    """Occasions from today to `within_days` ahead, with how many days away."""
    out = []
    for year in {today.year, (today + timedelta(days=within_days)).year}:
        for o in on_year(year):
            days = (o["date"] - today).days
            if 0 <= days <= within_days:
                out.append({**o, "days": days, "date": o["date"].isoformat()})
    return sorted(out, key=lambda o: o["days"])
