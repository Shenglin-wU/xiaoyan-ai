"""Clickable research sources — web_search/web_fetch urls must reach the reply as
structured {label,url} source_list items (not bare site-name text)."""

from __future__ import annotations

from app.agent import loop
from app.agent import response_formatter as rf
from app.tools import results


# ── loop._track_sources: collect real links from research tools ──────────────
def test_track_sources_from_web_search():
    ctx: dict = {}
    r = results.ok("找到 3 筆", data={"results": [
        {"title": "地產站報導", "url": "https://realestate.example/news/1"},
        {"title": "星島頭條", "url": "https://stheadline.example/a"},
        {"title": "無網址", "url": ""},
    ]})
    loop._track_sources(ctx, "web_search", r)
    assert [(s["title"], s["url"], s["kind"]) for s in ctx["sources"]] == [
        ("地產站報導", "https://realestate.example/news/1", "found"),
        ("星島頭條", "https://stheadline.example/a", "found"),
    ]


def test_track_sources_web_fetch_upgrades_same_url_to_read():
    ctx: dict = {}
    loop._track_sources(ctx, "web_search", results.ok(data={"results": [
        {"title": "A", "url": "https://a.example/x"}]}))
    loop._track_sources(ctx, "web_fetch", results.ok(data={
        "title": "A 全文", "final_url": "https://a.example/x"}))     # same url → upgrade to read
    loop._track_sources(ctx, "web_fetch", results.ok(data={
        "title": "B 全文", "final_url": "https://b.example/y"}))
    assert [s["url"] for s in ctx["sources"]] == ["https://a.example/x", "https://b.example/y"]
    a = next(s for s in ctx["sources"] if s["url"].endswith("/x"))
    assert a["kind"] == "read" and a["title"] == "A 全文"           # web_fetch (exact) wins


def test_track_sources_ignores_non_research_and_failed():
    ctx: dict = {}
    loop._track_sources(ctx, "browser_click", results.ok(data={"results": [
        {"title": "x", "url": "https://x.example"}]}))
    fail = results.fail("search_unavailable")
    fail.data = {"results": [{"title": "y", "url": "https://y.example"}]}
    loop._track_sources(ctx, "web_search", fail)
    assert "sources" not in ctx


# ── formatter: normalise + render a clickable source_list block ──────────────
def test_normalize_sources_dicts_and_strings():
    items = rf._normalize_sources([
        {"title": "地產站", "url": "https://realestate.example/n"},
        {"source": "星島", "href": "https://st.example/a"},
        "純文字來源",                                   # legacy string → plain label
        {"title": "壞網址", "url": "javascript:alert(1)"},  # non-http → not clickable
        {"title": "地產站", "url": "https://realestate.example/n"},  # dup → dropped
    ])
    assert items == [
        {"label": "地產站", "url": "https://realestate.example/n"},
        {"label": "星島", "url": "https://st.example/a"},
        {"label": "純文字來源", "url": ""},
        {"label": "壞網址", "url": ""},
    ]


def test_format_reply_emits_clickable_source_list():
    fmt = rf.format_reply("今天的房市重點如下。", sources=[
        {"title": "地產站", "url": "https://realestate.example/n"},
        {"title": "星島頭條", "url": "https://st.example/a"}])
    sl = [b for b in fmt["content_blocks"] if b["type"] == "source_list"]
    assert len(sl) == 1
    assert sl[0]["items"][0] == {"label": "地產站", "url": "https://realestate.example/n"}
    assert all(it["url"].startswith("https://") for it in sl[0]["items"])
    # display_text stays clean (no raw urls dumped into the prose), labels still shown
    assert "地產站" in fmt["display_text"] and "https://" not in fmt["display_text"]


def test_format_reply_no_sources_no_block():
    fmt = rf.format_reply("一般回答。", sources=None)
    assert not [b for b in fmt["content_blocks"] if b["type"] == "source_list"]


# ── polish: precise-first ordering + honest no-fabrication ───────────────────
def test_read_page_ranks_above_search_hit():
    items = rf._normalize_sources([
        {"title": "搜到的", "url": "https://x.example/a/b", "kind": "found"},
        {"title": "讀過的", "url": "https://y.example/page", "kind": "read"},
    ])
    assert items[0]["label"] == "讀過的"          # the exact page 小言 read comes first


def test_homepage_section_dropped_when_deeper_same_site_exists():
    items = rf._normalize_sources([
        {"title": "版面", "url": "https://news.ltn.com.tw/category/news/"},        # section
        {"title": "首頁", "url": "https://news.ltn.com.tw/"},                       # homepage
        {"title": "那篇", "url": "https://news.ltn.com.tw/news/article/123456.html"},  # article
    ])
    urls = [i["url"] for i in items]
    assert urls == ["https://news.ltn.com.tw/news/article/123456.html"]   # only the article


def test_homepage_kept_when_it_is_the_only_source_for_that_site():
    items = rf._normalize_sources([{"title": "", "url": "https://acme.example/"}])
    assert len(items) == 1 and items[0]["url"] == "https://acme.example/"


def test_label_falls_back_to_site_name_not_bare_url():
    items = rf._normalize_sources([{"url": "https://www.estate.ltn.com.tw/article/9"}])
    assert items[0]["label"] == "estate.ltn.com.tw"   # www stripped, host as label


def test_article_pages_rank_above_section_pages():
    items = rf._normalize_sources([
        {"title": "版面A", "url": "https://a.example/category/news/", "kind": "found"},
        {"title": "文章B", "url": "https://b.example/story/2025/8829804", "kind": "found"},
    ])
    assert items[0]["label"] == "文章B"               # article-looking before section
