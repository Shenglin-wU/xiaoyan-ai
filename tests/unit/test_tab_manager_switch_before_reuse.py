"""通用 Web Agent §3.2: tab_manager must SWITCH to the selected tab before navigating
within it, and record the switch trace; reuse a playing media tab for a media task."""

from __future__ import annotations

from app.browser import tab_manager as tm

_YT_URL = "https://www.youtube.com/results?search_query=relax"


class Ops:
    def __init__(self, tabs):
        self.tabs = tabs
        self.reuse_calls = []
        self.opened = []

    def read_tabs(self):
        return self.tabs

    def reuse(self, tab, url):
        # records that switch happened before navigate
        self.reuse_calls.append((tab.get("title"), url))
        return {"success": True, "switch_tab_success": True}

    def open_new(self, url):
        self.opened.append(url)
        return {"success": True}


def test_reuse_records_switch_and_selected_tab():
    ops = Ops([{"url": "https://www.youtube.com/watch?v=a", "title": "放鬆音樂 - YouTube",
                "role": "task", "media_playing": True}])
    r = tm.open_or_reuse(target_url=_YT_URL, platform="youtube", task_type="media", ops=ops)
    assert r["reused_existing_tab"] is True and r["created_new_tab"] is False
    assert r["switch_tab_success"] is True
    assert r["selected_tab_title"] == "放鬆音樂 - YouTube"
    assert ops.opened == []                       # did not open a new tab


def test_no_match_opens_new():
    ops = Ops([{"url": "https://news.example", "title": "News", "role": "task"}])
    r = tm.open_or_reuse(target_url=_YT_URL, platform="youtube", task_type="media", ops=ops)
    assert r["created_new_tab"] is True and ops.opened == [_YT_URL]
