"""stock_quote against the exchanges' real open data (skipped when offline)."""

from __future__ import annotations

import socket

import pytest

from app.agent import executor
from app.tools import manifest


def _online() -> bool:
    try:
        socket.create_connection(("openapi.twse.com.tw", 443), timeout=3).close()
        return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _online(), reason="needs the TWSE open data")


def _run(args):
    return executor.run_tool("stock_quote", args, confirmed=False)


def test_listed_and_otc_quotes_with_their_time_and_recent_closes():
    r = _run({"stocks": ["台積電", "6488", "這家公司不存在"]})
    assert r.success and r.verified and "exchange_open_data" in r.verification_evidence
    tsmc = next(q for q in r.data["quotes"] if q["code"] == "2330")
    assert tsmc["name"] == "台積電" and tsmc["market"] == "上市" and tsmc["price"] > 0
    assert tsmc["as_of"][:2] == "20" and len(tsmc["recent_closes"]) >= 5
    assert tsmc["recent_closes"][-1][0][:2] == "20"            # ROC dates turned into ISO
    # What a 「走勢」 reply may say comes from here: session, volume, the recent range.
    assert tsmc["session"] in ("收盤", "盤中") and tsmc["session"] in r.summary
    recent = tsmc["recent"]
    assert recent["low_close"] <= recent["last_close"] <= recent["high_close"]
    assert recent["avg_volume_lots"] > 0 and "日均量" in r.summary
    assert any(q["market"] == "上櫃" for q in r.data["quotes"])
    assert r.data["not_found"] == ["這家公司不存在"] and "資料時間" in r.summary
    manifest.record([{"tool_name": "stock_quote",
                      "test_name": "test_listed_and_otc_quotes_with_their_time_and_recent_closes",
                      "passed": True}])


def test_nothing_asked_or_nothing_found_is_said_plainly():
    assert _run({"stocks": []}).error_type == "no_stock"
    assert _run({"stocks": ["完全不存在的股票名稱"]}).error_type == "stock_not_found"
