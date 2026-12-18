from __future__ import annotations

from app.context import browser_habits as bh
from app.context import computer_environment as ce


def test_recommend_includes_authorized_browser_habits(monkeypatch):
    monkeypatch.setattr(bh, "load_saved_index",
                        lambda: {"saved": True, "top_domains": [{"domain": "twfzai.com"}]})

    rec = ce.recommend("open my common website")

    assert rec["authorized_browser_habits"]["top_domains"][0]["domain"] == "twfzai.com"
