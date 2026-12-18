"""台灣地震工具整合測試(真打 USGS 免金鑰官方源)→ 記 manifest 公開。連不上就誠實 skip。"""
from __future__ import annotations

import pytest

from app.agent import executor
from app.tools import manifest


def test_taiwan_earthquake_returns_real_data():
    r = executor.run_tool("taiwan_earthquake", {"min_magnitude": 4.0, "limit": 5})
    if not r.success and getattr(r, "error_type", "") == "source_unreachable":
        pytest.skip("USGS unreachable — honest skip")
    assert r.success and r.executed and r.verified, getattr(r, "error_type", r)
    assert "count" in r.data and isinstance(r.data.get("quakes"), list)
    # count>0 時每筆要有規模與地點;count==0 也是誠實成功
    for q in r.data["quakes"]:
        assert q.get("magnitude") is not None and q.get("place")
    manifest.record([{"tool_name": "taiwan_earthquake",
                      "test_name": "test_taiwan_earthquake_returns_real_data",
                      "passed": True}])
