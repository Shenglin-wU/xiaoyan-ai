"""stock_quote says whether a price is the close, and what the recent days show."""

from __future__ import annotations

from datetime import datetime

from app.tools import stock_quote as sq

NOW = datetime(2026, 10, 5, 11, 0, tzinfo=sq.TAIPEI)


def test_close_or_intraday():
    """「台積電最近走勢」 called a 13:30 price the close and an intraday one at once."""
    assert sq._session({"d": "20261005", "t": "13:30:00"}, NOW) == "收盤"
    assert sq._session({"d": "20261005", "t": "10:42:10"}, NOW) == "盤中"
    assert sq._session({"d": "20261002", "t": "11:00:00"}, NOW) == "收盤"   # an earlier day


def test_the_recent_range_is_what_a_reply_may_claim():
    stats, line = sq._range_line([("2026-09-30", 2460.0, 20000), ("2026-10-01", 2510.0, 30000),
                                  ("2026-10-02", 2500.0, None)])
    assert (stats["low_close"], stats["high_close"], stats["avg_volume_lots"]) == (2460, 2510, 25000)
    assert "2460～2510" in line and "日均量約 25,000 張" in line
