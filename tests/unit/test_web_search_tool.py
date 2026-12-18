"""Web search tool + client (offline, injected backend).

Locks the logic WITHOUT network: result shaping, honest failures (empty query / backend
down / zero hits), and the tool contract through the executor. The REAL DuckDuckGo call
lives in tests/integration/test_web_search_live.py and records the manifest.
"""

from __future__ import annotations

from app.agent import executor
from app.research import web_search as ws


def _fake_backend(rows):
    def be(query, max_results, region):
        return rows[:max_results]
    return be


# ── client: shaping + honest behaviour ───────────────────────────────────────
def test_search_shapes_results():
    rows = [{"title": "台積電 股價", "href": "https://tw.stock.yahoo.com/quote/2330.TW",
             "body": "走勢圖…"}]
    res = ws.search("台積電 股價", backend=_fake_backend(rows))
    assert res["ok"] and res["count"] == 1
    r0 = res["results"][0]
    assert r0["title"] == "台積電 股價" and r0["url"].startswith("https://")
    assert r0["snippet"] == "走勢圖…"


def test_search_empty_query_is_rejected():
    assert ws.search("   ")["error"] == "empty_query"


def test_search_backend_failure_is_honest_not_faked():
    def boom(q, n, region):
        raise RuntimeError("ratelimited")
    res = ws.search("任何東西", backend=boom)
    assert res["ok"] is False and res["error"] == "search_unavailable"
    assert "results" not in res            # never fabricated


def test_search_drops_results_without_url():
    rows = [{"title": "no url", "href": "", "body": "x"},
            {"title": "ok", "href": "https://example.com", "body": "y"}]
    res = ws.search("q", backend=_fake_backend(rows))
    assert res["count"] == 1 and res["results"][0]["url"] == "https://example.com"


def test_search_caps_max_results():
    rows = [{"title": str(i), "href": f"https://e/{i}", "body": ""} for i in range(50)]
    res = ws.search("q", max_results=999, backend=_fake_backend(rows))
    assert res["count"] <= ws.MAX_RESULTS_CAP


# ── tool contract through the executor (backend mocked off network) ──────────
def test_web_search_tool_returns_verified(monkeypatch):
    monkeypatch.setattr(ws, "search", lambda q, **k: {
        "ok": True, "query": q, "count": 2,
        "results": [{"title": "A", "url": "https://a.com", "snippet": "sa"},
                    {"title": "B", "url": "https://b.com", "snippet": "sb"}]})
    r = executor.run_tool("web_search", {"query": "今天新聞"}, confirmed=False)
    assert r.success and r.verified
    assert "duckduckgo_results" in r.verification_evidence
    assert r.data["count"] == 2


def test_web_search_tool_empty_query_is_honest():
    r = executor.run_tool("web_search", {"query": "  "}, confirmed=False)
    assert not r.success and r.error_type == "empty_query"


def test_web_search_tool_backend_down_is_honest(monkeypatch):
    monkeypatch.setattr(ws, "search", lambda q, **k: {"ok": False, "error": "search_unavailable"})
    r = executor.run_tool("web_search", {"query": "x"}, confirmed=False)
    assert not r.success and r.error_type == "search_unavailable"


def test_web_search_tool_zero_hits_is_honest_not_faked(monkeypatch):
    monkeypatch.setattr(ws, "search", lambda q, **k: {"ok": True, "query": q,
                                                      "count": 0, "results": []})
    r = executor.run_tool("web_search", {"query": "asdkjhqweqwe"}, confirmed=False)
    assert r.success and r.data["count"] == 0
    assert "web_search_ran_no_hits" in r.verification_evidence


def test_search_times_out_on_hung_backend():
    """A backend that hangs must not freeze the turn — search() gives up at timeout_s
    and returns an honest search_timeout (使用者:速度要快 + 防卡死)."""
    import time

    def _hung(query, max_results, region):
        time.sleep(5)            # simulate a stuck DuckDuckGo call
        return []

    out = ws.search("台北天氣", backend=_hung, timeout_s=0.3)
    assert out["ok"] is False and out["error"] == "search_timeout", out


def test_search_fast_backend_unaffected_by_timeout():
    out = ws.search("台北天氣", backend=_fake_backend(
        [{"title": "T", "href": "https://x.tw", "body": "b"}]), timeout_s=5.0)
    assert out["ok"] and out["count"] == 1
