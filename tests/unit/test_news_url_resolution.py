"""Google News redirect resolution: 「第N個」 reading must resolve the GN shell url to the
real publisher article (via headline search) and read THAT — never summarise the
「Google 新聞」 shell. Honest when it can't resolve.
"""

from __future__ import annotations

from app.agent import news_research as nr
from app.agent import router


# ── pure helpers ─────────────────────────────────────────────────────────────
def test_section_feed_for_broad_categories():
    # broad categories → Google News section topic (fresh today's headlines)
    assert nr._section_for("國際新聞") == "WORLD"
    assert nr._section_for("財經新聞") == "BUSINESS"
    assert nr._section_for("科技") == "TECHNOLOGY"
    assert nr._section_for("體育新聞") == "SPORTS"
    assert nr._section_for("娛樂") == "ENTERTAINMENT"
    assert nr._section_for("國際") == "WORLD"          # normalize may or may not append 新聞
    # specific topics keep keyword search — a category word as a SUBSTRING must NOT match
    assert nr._section_for("台積電") is None
    assert nr._section_for("房市") is None
    assert nr._section_for("台灣台積電") is None         # 含「台灣」但是特定主題
    assert nr._section_for("金融科技") is None           # fintech, not 財經/科技 版面
    assert nr._section_for("國際油價") is None
    assert nr._section_for("全球半導體") is None
    assert nr._section_for("") is None


def test_feed_url_routing():
    assert nr._feed_url("", "新聞").startswith("https://news.google.com/rss?")       # general TOP
    assert "headlines/section/topic/WORLD" in nr._feed_url("國際新聞", "國際新聞 新聞")  # category
    assert "rss/search?q=" in nr._feed_url("台積電", "台積電 新聞")                      # specific


def test_search_url_has_single_question_mark_and_region_params():
    """Regression: the search URL must join region params with & — a second ? made
    hl/gl/ceid part of the q value, breaking region+recency (房地產→1 則離題 bug)."""
    for topic, query in [("台積電", "台積電 新聞"), ("房地產", "房地產 新聞"), ("川普", "川普 新聞")]:
        url = nr._feed_url(topic, query)
        assert url.count("?") == 1, url                 # exactly one query-string separator
        assert "&hl=zh-TW" in url and "gl=TW" in url     # region params are real params, not in q
        assert "新聞?hl" not in url                       # the exact bug shape must never recur


def test_top_and_section_urls_keep_their_leading_question_mark():
    """TOP / section URLs have NO query string, so _GN_TAIL's leading ? is correct there."""
    assert nr._feed_url("", "新聞").count("?") == 1
    assert "?hl=zh-TW" in nr._feed_url("", "新聞")
    assert nr._feed_url("國際新聞", "國際新聞 新聞").count("?") == 1


def test_is_google_news_url():
    assert nr.is_google_news_url("https://news.google.com/rss/articles/CBMiXXX")
    assert not nr.is_google_news_url("https://money.udn.com/x/1")


def test_clean_headline_strips_source_suffix():
    assert nr.clean_headline("台灣房市會跌嗎？ - LINE TODAY", "LINE TODAY") == "台灣房市會跌嗎？"
    assert nr.clean_headline("房市快報｜經濟日報", "經濟日報") == "房市快報"
    assert nr.clean_headline("某標題 - 中時新聞網") == "某標題"           # generic short tail


def test_pick_article_url_prefers_real_article_over_aggregators_and_sections():
    results = [
        {"url": "https://news.google.com/rss/articles/CBMi"},      # aggregator → skip
        {"url": "https://zh.wikipedia.org/wiki/X"},                # wiki → skip
        {"url": "https://today.line.me/tw/v3/publisher/103214"},   # publisher section → skip
        {"url": "https://www.myhousing.com.tw/n/n01/278178/"},     # real article ✓
    ]
    assert nr.pick_article_url(results) == "https://www.myhousing.com.tw/n/n01/278178/"


def test_pick_article_url_none_when_only_aggregators():
    assert nr.pick_article_url([{"url": "https://news.google.com/x"},
                                {"url": "https://www.google.com/search?q=x"}]) is None


def test_resolve_article_url_uses_injected_search():
    def fake_search(q, **k):
        return {"ok": True, "results": [
            {"url": "https://news.google.com/x"},
            {"url": "https://realestate.example/news/123456.html"}]}
    real = nr.resolve_article_url("某房市新聞標題 - 某媒體", "某媒體", search=fake_search)
    assert real == "https://realestate.example/news/123456.html"


def test_resolve_article_url_none_on_search_fail():
    assert nr.resolve_article_url("x", search=lambda q, **k: {"ok": False}) is None


# ── router read path: GN url → resolve → read real article ───────────────────
def _seed(cid, cands):
    router._LAST_CANDIDATES[cid] = cands


def test_list_reference_resolves_gn_url_and_reads_real_article(monkeypatch):
    gn = "https://news.google.com/rss/articles/CBMiABC"
    _seed("gn-1", [{"index": 1, "name": "甲", "url": "https://a/1"},
                   {"index": 2, "name": "房市快報 - LINE TODAY", "url": gn, "source": "LINE TODAY"}])
    monkeypatch.setattr("app.agent.news_research.resolve_article_url",
                        lambda name, source="", **k: "https://real.example/n/278178/")
    captured = {}

    def fake_read(url, **k):
        captured["url"] = url
        return {"ok": True, "title": "房市快報全文", "final_url": url,
                "text": "5月房市買氣月增12%、年增23%，自住買盤回流。"}

    monkeypatch.setattr("app.browser.web_read.read", fake_read)
    monkeypatch.setattr("app.agent.skills.read_webpage._summarize",
                        lambda title, text: "重點：5月房市買氣回升。")

    env = router._resolve_list_reference("gn-1", "第二個幫我提取重點")
    assert env["meta"]["reason"] == "list_reference_read"
    assert captured["url"] == "https://real.example/n/278178/"        # read the REAL article
    assert "5月房市買氣回升" in env["friendly_message"]
    assert env["sources"][0]["url"] == "https://real.example/n/278178/"
    assert "Google 新聞" not in env["friendly_message"]


def test_list_reference_honest_when_only_gn_shell(monkeypatch):
    gn = "https://news.google.com/rss/articles/CBMiABC"
    _seed("gn-2", [{"index": 1, "name": "某新聞", "url": gn, "source": "X"}])
    monkeypatch.setattr("app.agent.news_research.resolve_article_url",
                        lambda name, source="", **k: None)             # couldn't resolve
    monkeypatch.setattr("app.browser.web_read.read",
                        lambda url, **k: {"ok": True, "title": "Google 新聞",
                                          "final_url": url, "text": "Google 新聞"})
    monkeypatch.setattr("app.agent.skills.read_webpage._summarize",
                        lambda title, text: (_ for _ in ()).throw(AssertionError("must not summarise shell")))
    env = router._resolve_list_reference("gn-2", "第一個提取重點")
    assert env["meta"]["reason"] == "list_reference_unreadable"
    assert "抓不到原文" in env["friendly_message"]                     # honest, no fake重點
    assert "Google" in env["friendly_message"]


def test_name_match_resolves_listed_topic_not_memory():
    _seed("nm", [{"index": 1, "name": "美中元首會晤", "url": "https://a/1"},
                 {"index": 2, "name": "川習會落幕 五大重點 - 經濟日報", "url": "https://a/2"}])
    t = router._name_match_target("nm", "川習會結束 重點幫我整理出來")
    assert t and t["url"] == "https://a/2"
    assert router._name_match_target("nm", "幫我查天氣") is None     # no false match


def test_list_reference_reads_named_topic_article_not_memory(monkeypatch):
    gn = "https://news.google.com/rss/articles/CBMiZZZ"
    _seed("nm2", [{"index": 1, "name": "川習會落幕 - 經濟日報", "url": gn, "source": "經濟日報"}])
    monkeypatch.setattr("app.agent.news_research.resolve_article_url",
                        lambda name, source="", **k: "https://real.example/n/9")
    monkeypatch.setattr("app.browser.web_read.read",
                        lambda url, **k: {"ok": True, "title": "川習會落幕全文", "final_url": url,
                                          "text": "美國總統川普與中國領導人習近平會面，關係降溫。"})
    monkeypatch.setattr("app.agent.skills.read_webpage._summarize",
                        lambda title, text: "重點：川普與習近平會面，雙方關係降溫。")
    env = router._resolve_list_reference("nm2", "川習會 重點幫我整理")
    assert env["meta"]["reason"] == "list_reference_read"
    assert "川普" in env["friendly_message"] and "拜登" not in env["friendly_message"]


def test_looks_like_gn_shell():
    assert router._looks_like_gn_shell({"title": "Google 新聞", "text": "Google 新聞"})
    assert not router._looks_like_gn_shell(
        {"title": "房市快報全文", "text": "5月房市買氣月增12%，自住買盤回流，市場觀望。"})


# ── section/landing page must NOT be read as an article (the 第15則 bug) ──────
def test_looks_article_rejects_section_and_listing_pages():
    # the real bug: 工商時報即時新聞房地產「版面頁」was wrongly treated as an article
    assert not nr._looks_article("https://www.ctee.com.tw/livenews/house")
    assert not nr._looks_article("https://example.com/politics/election")  # bare two-seg landing
    assert not nr._looks_article("https://site.com/category/house")
    assert not nr._looks_article("https://site.com/")                      # homepage
    # real articles still pass: numeric id / page extension / title slug
    assert nr._looks_article("https://www.ctee.com.tw/news/20260627001234")
    assert nr._looks_article("https://realestate.example/news/123456.html")
    assert nr._looks_article("https://www.myhousing.com.tw/n/n01/278178/")
    assert nr._looks_article("https://site.com/world/taiwan-housing-price-surge-today")


def test_pick_article_url_section_never_beats_real_article():
    # 版面頁 listed FIRST must not win over the real article behind it
    results = [{"url": "https://www.ctee.com.tw/livenews/house"},       # 版面頁
               {"url": "https://www.ctee.com.tw/news/20260627009999"}]  # real article
    assert nr.pick_article_url(results) == "https://www.ctee.com.tw/news/20260627009999"


def test_pick_article_url_none_when_only_section_pages():
    # only 版面頁 → None, so the caller stays honest instead of reading junk
    assert nr.pick_article_url([{"url": "https://www.ctee.com.tw/livenews/house"},
                                {"url": "https://site.com/category/realestate"}]) is None


def test_looks_article_rejects_listing_class_not_just_one_url():
    # Codex review probe URLs: the whole bug CLASS (分類詞-news / 即時 / 日期 archive),
    # not only ctee/livenews/house. These are listing pages → must NOT be read as articles.
    for u in ("https://site.com/latest-news",
              "https://site.com/breaking-news",
              "https://site.com/world-news",
              "https://site.com/news/2026/06/27/",        # date archive (year ≠ article id)
              "https://site.com/realtime/news"):
        assert not nr._looks_article(u), u
    # only these listing pages present → honest None
    assert nr.pick_article_url([{"url": "https://site.com/latest-news"},
                                {"url": "https://site.com/news/2026/06/27/"}]) is None


def test_looks_article_accepts_dated_articles_rejects_date_archive():
    # /YYYY/MM/DD/<slug> is the dominant real-article shape (Guardian/NYT/BBC/WaPo) —
    # a 2-word slug like alexei-navalny only reads because of the date signal.
    assert nr._looks_article("https://www.theguardian.com/world/2024/feb/16/alexei-navalny")
    assert nr._looks_article("https://www.nytimes.com/politics/2024/11/05/election-results")
    assert nr._looks_article("https://site.com/2026/06/27/taiwan-housing-prices-cool")
    # a pure date archive (nothing after the date) is still a listing → not an article
    assert not nr._looks_article("https://site.com/news/2026/06/27/")
    assert not nr._looks_article("https://site.com/news/2026/06/27")
    # a 「年 + 分類」 page is NOT a dated article (needs a real /YYYY/MM/DD/ block)
    assert not nr._looks_article("https://example.com/2024/sports")
    assert not nr._looks_article("https://example.com/news/2024/sports")


def test_looks_article_accepts_liveblog_with_strong_id():
    # a liveblog ARTICLE with a real id is readable — bare "live" segment must not kill it
    assert nr._looks_article("https://www.bbc.com/news/live/68812345")
    assert nr._looks_article("https://site.com/2026/06/27/taiwan-housing-price-surge-today")
    # but a signal-less live landing is still rejected
    assert not nr._looks_article("https://www.bbc.com/news/live/")


def test_list_reference_honest_link_when_real_article_unreadable(monkeypatch):
    # a normal (non-GN) item url that can't be read → honest 「抓不到原文，可點連結看」, never blank
    _seed("nr-fail", [{"index": 1, "name": "房市快報",
                       "url": "https://www.ctee.com.tw/livenews/house"}])
    monkeypatch.setattr("app.browser.web_read.read",
                        lambda url, **k: {"ok": False, "error": "fetch_failed"})
    env = router._resolve_list_reference("nr-fail", "第一個幫我提取重點")
    assert env["meta"]["reason"] == "list_reference_unreadable"
    assert "抓不到" in env["friendly_message"]
    assert "可以點這個連結看原文" in env["friendly_message"]
    assert "https://www.ctee.com.tw/livenews/house" in env["friendly_message"]
    assert env["meta"]["error_type"] == "fetch_failed"
