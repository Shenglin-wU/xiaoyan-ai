"""tw_holidays reads the government's own working calendar (data.gov.tw dataset 14718).

「下一個連假是什麼時候」 (2026-10-25) was answered 「2027 元旦」 from news articles; the
calendar had 10/26 補假 and the 12/25 行憲紀念日 long weekend."""

from __future__ import annotations

import datetime as dt

import pytest

from app.agent import executor, tw_calendar
from app.tools import manifest


def _reachable() -> bool:
    try:
        return bool(tw_calendar.year_days(2026))
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _reachable(), reason="data.gov.tw unreachable (offline)")


def test_the_official_calendar_answers_long_weekends_days_and_years(monkeypatch):
    from app.tools import tw_holidays

    monkeypatch.setattr(tw_holidays, "_today", lambda: dt.date(2026, 10, 25))
    nxt = executor.run_tool("tw_holidays", {}, confirmed=False)
    assert nxt.success and nxt.verified, nxt.error_message
    runs = nxt.data["long_weekends"]
    assert runs[0]["first"] == "2026-10-24" and runs[0]["last"] == "2026-10-26"   # in progress
    assert runs[1]["first"] == "2026-12-25" and "行憲紀念日" in runs[1]["holidays"]
    assert "現在就在連假中" in nxt.summary

    christmas = executor.run_tool("tw_holidays", {"kind": "day", "date": "2026-12-25"}, confirmed=False)
    assert christmas.success and "放假" in christmas.summary and "行憲紀念日" in christmas.summary
    ordinary = executor.run_tool("tw_holidays", {"kind": "day", "date": "2026-11-04"}, confirmed=False)
    assert "一般上班日" in ordinary.summary

    year = executor.run_tool("tw_holidays", {"kind": "year", "year": 2027}, confirmed=False)
    assert year.success and any(h["note"] == "開國紀念日" for h in year.data["holidays"])
    manifest.record([{"tool_name": "tw_holidays",
                      "test_name": "test_the_official_calendar_answers_long_weekends_days_and_years",
                      "passed": True}])
