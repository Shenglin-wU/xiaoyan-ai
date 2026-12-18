from app.agent import router, router_state


def test_clean_chinese_news_digest_followup_uses_previous_candidates(monkeypatch):
    cid = "clean-news-digest"
    router_state.LAST_CANDIDATES[cid] = [
        {
            "index": i,
            "name": f"房地產新聞標題 {i}",
            "url": f"https://news.google.com/rss/articles/{i}",
            "source": "測試媒體",
            "date": "2026-07-16",
        }
        for i in range(1, 6)
    ]

    monkeypatch.setattr(
        "app.agent.news_research.resolve_article_url",
        lambda title, source="": f"https://publisher.example/{title}",
    )
    monkeypatch.setattr(
        "app.browser.web_read.read",
        lambda url: {
            "ok": True,
            "title": "測試標題",
            "text": f"{url} 的房地產新聞內容，包含市場變化與政策觀察。",
        },
    )
    monkeypatch.setattr(
        "app.agent.skills.read_webpage._summarize",
        lambda title, text: text[:40],
    )
    monkeypatch.setattr(
        "app.agent.news_research.recent_news",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not re-search")),
    )

    env = router._resolve_news_digest_from_last_list(
        cid,
        "我只想知道標題、以及內容",
    )

    assert env is not None
    assert env["meta"]["reason"] == "news_digest_from_last_list"
    assert env["meta"]["count"] == 5
    assert env["metrics"]["tool_calls"] == 5
    assert "上一輪列出的 5 則新聞" in env["friendly_message"]
    assert "1. 房地產新聞標題 1" in env["friendly_message"]
    assert "5. 房地產新聞標題 5" in env["friendly_message"]
    assert "只找到 2 則" not in env["friendly_message"]

