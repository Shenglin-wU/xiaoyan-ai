"""§8/§16.3: keyboard focus navigation collects result links and skips ads / Shorts /
search box / filters / nav."""

from __future__ import annotations

from app.browser import focus_navigator
from app.browser import keyboard_focus_nav as kbd


def test_focus_filters_ads_shorts_nav(monkeypatch):
    raw = {"available": True, "links": [
        {"name": "熱血搖滾現場", "clickable_point": [10, 20]},
        {"name": "搜尋", "clickable_point": [1, 1]},
        {"name": "登入", "clickable_point": [2, 2]},
        {"name": "精彩 Shorts", "href": "https://x/shorts/a", "clickable_point": [3, 3]},
        {"name": "贊助 廣告", "clickable_point": [4, 4]},
        {"name": "另一首熱血歌", "clickable_point": [5, 5]},
    ]}
    monkeypatch.setattr(kbd, "collect_focusable_links", lambda h, **k: raw)
    r = focus_navigator.collect("123")
    names = [l["name"] for l in r["links"]]
    assert names == ["熱血搖滾現場", "另一首熱血歌"]
    assert all(l["source"] == "focus" for l in r["links"])


def test_focus_honest_when_unavailable(monkeypatch):
    monkeypatch.setattr(kbd, "collect_focusable_links",
                        lambda h, **k: {"available": False, "links": [], "reason": "x"})
    assert focus_navigator.collect("123")["available"] is False
