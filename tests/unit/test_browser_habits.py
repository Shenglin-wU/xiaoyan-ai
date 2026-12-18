from app.context import browser_habits as bh


def test_browser_habits_sanitizes_urls_and_privacy(monkeypatch, tmp_path):
    monkeypatch.setattr(bh, "read_bookmarks", lambda limit=300: [{
        "title": "Search",
        "url": "https://example.com/path",
        "domain": "example.com",
        "category": "search",
        "source": "bookmark",
    }])
    monkeypatch.setattr(bh, "read_history_summary", lambda days=30, limit=80: [{
        "title": "Private query",
        "url": "https://example.com/private",
        "domain": "example.com",
        "category": "search",
        "visit_count": 3,
        "source": "history_summary",
    }])
    monkeypatch.setattr(bh, "_current_tabs", lambda: [{
        "title": "Current",
        "domain": "docs.google.com",
        "category": "office",
        "source": "current_tab",
    }])
    monkeypatch.setattr(bh, "_INDEX_PATH", tmp_path / "browser_habits_index.json")

    assert bh._safe_url("https://example.com/a?token=secret#frag") == "https://example.com/a"
    idx = bh.build_index(include_history=True, save=True, max_items=10)
    assert idx["privacy"]["reads_browser_history"] is True
    assert idx["privacy"]["reads_cookies"] is False
    assert idx["privacy"]["reads_passwords"] is False
    assert idx["counts"]["history_items"] == 1
    assert idx["top_domains"][0]["domain"] == "example.com"
    saved = bh.load_saved_index()
    assert saved and saved["saved"] is True
    assert "history_summary" not in saved


def test_browser_habits_default_does_not_read_history(monkeypatch):
    called = {"history": 0}
    monkeypatch.setattr(bh, "read_bookmarks", lambda limit=300: [])
    monkeypatch.setattr(bh, "_current_tabs", lambda: [])

    def _history(*args, **kwargs):
        called["history"] += 1
        return []

    monkeypatch.setattr(bh, "read_history_summary", _history)
    idx = bh.build_index(include_history=False, save=False)
    assert idx["privacy"]["reads_browser_history"] is False
    assert called["history"] == 0

