"""Anaphora over a prior list: 『列清單 → 第N個 提取重點』 must resolve to THAT item and
read it — never treat 「第二個」 as a new search term. Generic across news / web_search /
file listings.
"""

from __future__ import annotations

import pytest

from app.agent import loop, router
from app.tools import results


# ── loop records ANY list tool's items as last_candidates ────────────────────
def test_track_list_candidates_web_search():
    ctx: dict = {}
    loop._track_list_candidates(ctx, "web_search", results.ok(data={"results": [
        {"title": "甲新聞", "url": "https://a.example/1", "snippet": "x"},
        {"title": "乙新聞", "url": "https://b.example/2", "snippet": "y"},
        {"title": "無網址", "url": ""}]}))
    cands = ctx["last_candidates"]
    assert [c["index"] for c in cands] == [1, 2]
    assert cands[1] == {"index": 2, "name": "乙新聞", "url": "https://b.example/2", "snippet": "y"}


def test_track_list_candidates_file_list_and_search():
    ctx: dict = {}
    loop._track_list_candidates(ctx, "file_list", results.ok(data={"entries": [
        {"name": "報表.xlsx", "path": "C:/d/報表.xlsx", "is_dir": False},
        {"name": "圖片", "path": "C:/d/圖片", "is_dir": True}]}))
    assert ctx["last_candidates"][0] == {"index": 1, "name": "報表.xlsx",
                                         "path": "C:/d/報表.xlsx", "is_dir": False}
    ctx2: dict = {}
    loop._track_list_candidates(ctx2, "file_search", results.ok(data={"matches": [
        {"name": "a.txt", "path": "C:/a.txt"}]}))
    assert ctx2["last_candidates"][0]["path"] == "C:/a.txt"


def test_track_list_candidates_ignores_non_list_tools():
    ctx: dict = {}
    loop._track_list_candidates(ctx, "browser_click", results.ok(data={"results": [
        {"title": "x", "url": "https://x"}]}))
    assert "last_candidates" not in ctx


# ── news_list resolver records candidates with url ───────────────────────────
def test_news_list_records_candidates(monkeypatch):
    monkeypatch.setattr("app.agent.news_research.recent_news",
                        lambda topic, **k: {"ok": True, "items": [
                            {"title": "第一則", "url": "https://n/1", "source": "A", "published_at": "d1"},
                            {"title": "第二則", "url": "https://n/2", "source": "B", "published_at": "d2"}]})
    env = router._resolve_news_list("c1", "今天的房地產新聞", {})
    cands = env["context_update"]["last_candidates"]
    assert cands[1] == {"index": 2, "name": "第二則", "url": "https://n/2",
                        "source": "B", "date": "d2"}


# ── ordinal resolution against the cached list ───────────────────────────────
def _seed(cid, cands):
    router._LAST_CANDIDATES[cid] = cands


def test_ordinal_target_resolves_second_item():
    _seed("ord-1", [{"index": 1, "name": "甲", "url": "https://a/1"},
                    {"index": 2, "name": "乙", "url": "https://a/2"}])
    t = router._ordinal_target("ord-1", "第二個幫我提取重點")
    assert t and t["name"] == "乙" and t["url"] == "https://a/2"


def test_ordinal_target_none_without_list_or_ordinal():
    assert router._ordinal_target("nope", "第二個") is None
    _seed("ord-2", [{"index": 1, "name": "甲", "url": "https://a/1"}])
    assert router._ordinal_target("ord-2", "幫我查天氣") is None     # not an ordinal


# ── deterministic read: 第N個 + read intent + url → fetch+summarise THAT page ──
def test_list_reference_reads_the_ordinal_article(monkeypatch):
    _seed("read-1", [{"index": 1, "name": "甲", "url": "https://a/1"},
                     {"index": 2, "name": "乙新聞", "url": "https://a/2"}])
    monkeypatch.setattr("app.browser.web_read.read",
                        lambda url, **k: {"ok": True, "title": "乙新聞全文",
                                          "final_url": url, "text": "這是第二則的內文重點。"})
    monkeypatch.setattr("app.agent.skills.read_webpage._summarize",
                        lambda title, text: "重點：第二則在講內文。")
    env = router._resolve_list_reference("read-1", "第二個幫我提取重點")
    assert env is not None and env["meta"]["reason"] == "list_reference_read"
    assert "重點" in env["friendly_message"] and "乙新聞" in env["friendly_message"]
    assert env["sources"][0]["url"] == "https://a/2" and env["sources"][0]["kind"] == "read"
    # the list is kept so a follow-up 「第三個」 still resolves
    assert env["context_update"]["last_candidates"]


def test_list_reference_none_when_not_read_intent(monkeypatch):
    _seed("read-2", [{"index": 2, "name": "乙", "url": "https://a/2"}, ] * 0 +
          [{"index": 1, "name": "甲", "url": "https://a/1"},
           {"index": 2, "name": "乙", "url": "https://a/2"}])
    # "第二個刪掉" is an ordinal but NOT a read intent → don't auto-fetch
    assert router._resolve_list_reference("read-2", "把第二個刪掉") is None


def test_list_reference_none_for_file_item_handled_by_note():
    _seed("read-3", [{"index": 1, "name": "報表.xlsx", "path": "C:/報表.xlsx"}])
    # a file (no url) → resolver returns None; the loop gets a hint note instead
    assert router._resolve_list_reference("read-3", "第一個的內容") is None
    note = router._list_reference_note("read-3", "第一個的內容")
    assert "報表.xlsx" in note and "C:/報表.xlsx" in note and "搜尋關鍵字" in note


def test_list_reference_note_empty_without_ordinal():
    _seed("read-4", [{"index": 1, "name": "甲", "url": "https://a/1"}])
    assert router._list_reference_note("read-4", "幫我查股價") == ""
