"""Weather tool — REAL Open-Meteo forecast through the executor (records the manifest).

Hits the live, free, no-key Open-Meteo API for a Taiwan place and asserts a real, sane
forecast comes back through the registry — proving 查天氣 is direct (no browser). Skips
when the network/source is unreachable so offline CI stays green. On pass it records the
manifest so the `weather` tool is exposed to the LLM for the current app version.
"""

from __future__ import annotations

import pytest

from app.agent import executor
from app.research import weather as wx
from app.tools import manifest


def _reachable() -> bool:
    try:
        return wx.lookup("台北", days=1).get("ok") is True
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _reachable(),
                                reason="Open-Meteo unreachable (offline)")


def test_weather_tool_live_taipei_and_manifest():
    r = executor.run_tool("weather", {"location": "楊梅", "days": 3}, confirmed=False)
    assert r.success and r.verified, r
    data = r.data
    assert data["location"] == "楊梅"
    assert data["source"] == "tw_gazetteer"          # resolved to the RIGHT 楊梅
    assert len(data["days"]) == 3
    d0 = data["days"][0]
    # sane Taiwan summer-ish ranges + real fields present (not fabricated)
    assert d0["temp_max"] is not None and -10 < d0["temp_min"] < 45
    assert 0 <= d0["rain_prob"] <= 100
    assert d0["condition"]

    manifest.record([{"tool_name": "weather",
                      "test_name": "test_weather_tool_live_taipei_and_manifest",
                      "passed": True}])


def test_weather_resolves_taiwan_cities_live():
    # a city NOT needing the gazetteer embed path, end to end
    res = wx.lookup("高雄", days=1)
    assert res["ok"] and res["location"] == "高雄"
    assert res["days"][0]["temp_max"] is not None
