"""web_search read=N: one call searches and reads the top pages at the same time.

「勞保和國保差在哪」 took 22 s as search, read one page, search, read one page, search.
"""

from __future__ import annotations

import threading
import time

from app.agent import executor, loop
from app.browser import web_read
from app.research import web_search as search_backend
from app.tools import manifest

_ROWS = [{"title": f"頁 {i}", "url": f"https://fixture.invalid/{i}", "snippet": "摘要"}
         for i in range(5)]


def _fixture(monkeypatch, *, fail=()):
    monkeypatch.setattr(search_backend, "search",
                        lambda *a, **k: {"ok": True, "count": len(_ROWS), "results": _ROWS})
    active, peak = [0], [0]
    lock = threading.Lock()

    def read(url, timeout=5.0):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.2)
        with lock:
            active[0] -= 1
        if url.endswith(tuple(fail)):
            return {"ok": False, "error": "fetch_failed"}
        return {"ok": True, "title": "讀到 " + url[-1], "final_url": url,
                "text": "內文" * 2000, "truncated": False}

    monkeypatch.setattr(web_read, "read", read)
    return peak


def test_search_reads_the_top_pages_together(monkeypatch):
    peak = _fixture(monkeypatch)
    started = time.perf_counter()
    r = executor.run_tool("web_search", {"query": "勞保 國保 差別", "read": 3}, confirmed=False)
    took = time.perf_counter() - started
    assert r.success and r.executed and r.verified and "pages_read=3" in r.verification_evidence
    pages = r.data["pages"]
    assert [p["final_url"][-1] for p in pages] == ["0", "1", "2"]
    assert peak[0] == 3 and took < 0.5                    # together, not one after another
    assert all(p["page_content"].startswith("<<<UNTRUSTED_WEBPAGE_CONTENT") for p in pages)
    assert r.data["content_is_untrusted_data"] is True and pages[0]["truncated"] is True
    assert len(pages[0]["page_content"]) < 2700
    # The pages read count as read sources, so the reply cites them, not the bare hits.
    ctx: dict = {}
    loop._track_sources(ctx, "web_search", r)
    assert {s["url"] for s in ctx["sources"] if s["kind"] == "read"} == {
        "https://fixture.invalid/0", "https://fixture.invalid/1", "https://fixture.invalid/2"}

    manifest.record([{"tool_name": "web_search",
                      "test_name": "test_search_reads_the_top_pages_together", "passed": True}])


def test_pages_that_cannot_be_read_are_said_so(monkeypatch):
    _fixture(monkeypatch, fail=("0", "1"))
    r = executor.run_tool("web_search", {"query": "x", "read": 2}, confirmed=False)
    assert r.success and r.data["pages"] == [] and "讀不到" in r.summary
    plain = executor.run_tool("web_search", {"query": "x"}, confirmed=False)
    assert "pages" not in plain.data                      # read=0 reads nothing
    capped = executor.run_tool("web_search", {"query": "x", "read": 9}, confirmed=False)
    # read is capped at 3: pages 0-2 are tried, 0 and 1 fail, 2 is read; 3 is never tried.
    assert [p["final_url"][-1] for p in capped.data["pages"]] == ["2"]


def test_a_slow_page_is_not_waited_for(monkeypatch):
    """One slow site held the answer for its whole 5 s timeout."""
    from app.tools import web_search as tool

    _fixture(monkeypatch)
    fast = web_read.read

    def read(url, timeout=5.0):
        if url.endswith("0"):
            time.sleep(1.5)
        return fast(url, timeout=timeout)

    monkeypatch.setattr(web_read, "read", read)
    monkeypatch.setattr(tool, "READ_DEADLINE_S", 0.6)
    started = time.perf_counter()
    r = executor.run_tool("web_search", {"query": "x", "read": 3}, confirmed=False)
    assert time.perf_counter() - started < 1.2
    assert [p["final_url"][-1] for p in r.data["pages"]] == ["1", "2"]
