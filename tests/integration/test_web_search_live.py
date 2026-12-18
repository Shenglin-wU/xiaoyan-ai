"""Web search tool — REAL DuckDuckGo results through the executor (records the manifest).

Hits the live, free, no-key DuckDuckGo (ddgs) for a real query and asserts ranked results
come back through the registry — proving 小言 can look ANYTHING up directly (no browser).
Skips when ddgs isn't installed or the network is unreachable so offline CI stays green. On
pass it records the manifest so `web_search` is exposed to the LLM for this app version.
"""

from __future__ import annotations

import pytest

from app.agent import executor
from app.research import web_search as ws


def _reachable() -> bool:
    if not ws.engine_available():
        return False
    try:
        return ws.search("台北 天氣", max_results=2).get("ok") is True
    except Exception:  # noqa: BLE001
        return False


pytestmark = [
    pytest.mark.external_network,
    pytest.mark.skipif(not _reachable(), reason="external diagnostic source unreachable"),
]


def test_web_search_live_returns_results():
    r = executor.run_tool("web_search", {"query": "台積電 股價", "max_results": 5},
                          confirmed=False)
    assert r.success and r.verified, r
    data = r.data
    assert data["count"] >= 1
    top = data["results"][0]
    assert top["url"].startswith("http") and top["title"]    # real, not fabricated

def test_web_search_handles_arbitrary_topic_live():
    # "anything" — a knowledge query, not weather/stock
    res = ws.search("珠穆朗瑪峰 高度", max_results=3)
    assert res["ok"] and res["count"] >= 1
    assert all(r["url"].startswith("http") for r in res["results"])
