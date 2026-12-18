"""fuel_price reads CPC's own list prices.

「這週油價會漲還是跌」 (2026-10-25) took four rounds and cited articles from October and July."""

from __future__ import annotations

import pytest

from app.agent import executor
from app.tools import fuel_price, manifest


def _reachable() -> bool:
    try:
        return bool(fuel_price.parse(fuel_price._fetch()))
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _reachable(), reason="CPC price service unreachable (offline)")


def test_pump_prices_come_from_cpc_and_a_later_week_is_compared(monkeypatch, tmp_path):
    monkeypatch.setattr(fuel_price, "_history_file", lambda: tmp_path / "fuel.json")
    r = executor.run_tool("fuel_price", {}, confirmed=False)
    assert r.success and r.verified, r.error_message
    prices = r.data["prices"]
    assert {"92無鉛汽油", "95無鉛汽油", "98無鉛汽油"} <= set(prices)
    assert 15 < prices["95無鉛汽油"]["price"] < 60 and "中油牌價" in r.summary

    # A week later, 0.3 cheaper: the comparison is made from what was kept.
    real = fuel_price._fetch()
    since = prices["95無鉛汽油"]["since"]
    cheaper = real.decode("utf-8").replace(since + "T", "2099-01-01T")
    for name, p in prices.items():
        cheaper = cheaper.replace(f"<參考牌價>{p['price']:.4f}</參考牌價>",
                                  f"<參考牌價>{p['price'] - 0.3:.4f}</參考牌價>")
    later = fuel_price._price({}, fetch=lambda: cheaper.encode("utf-8"))
    assert "降了約 0.3 元" in later.summary
    manifest.record([{"tool_name": "fuel_price",
                      "test_name": "test_pump_prices_come_from_cpc_and_a_later_week_is_compared",
                      "passed": True}])
