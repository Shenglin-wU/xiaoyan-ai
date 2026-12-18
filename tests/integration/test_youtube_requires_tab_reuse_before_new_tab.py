"""通用 Agent 核心 §三 (整合層): a YouTube media task must check existing tabs and reuse
one before opening a new tab — including a playing YouTube tab.
"""

from __future__ import annotations

from app.browser import tab_manager as tm

_YT = "https://www.youtube.com/results?search_query=relax"


class Ops:
    def __init__(self, tabs):
        self.tabs = tabs
        self.opened = []
        self.read = 0

    def read_tabs(self):
        self.read += 1
        return self.tabs

    def reuse(self, tab, url):
        return {"success": True, "switch_tab_success": True}

    def open_new(self, url):
        self.opened.append(url)
        return {"success": True}


def test_scans_existing_tabs_before_opening():
    ops = Ops([{"url": "https://www.youtube.com/watch?v=x", "title": "YouTube",
                "role": "task", "media_playing": True}])
    r = tm.open_or_reuse(target_url=_YT, platform="youtube", task_type="media", ops=ops)
    assert ops.read >= 1                       # existing tabs were checked first
    assert r["reused_existing_tab"] is True
    assert ops.opened == []                    # no new tab opened


def test_opens_new_only_when_none_exist():
    ops = Ops([])
    r = tm.open_or_reuse(target_url=_YT, platform="youtube", task_type="media", ops=ops)
    assert ops.read >= 1 and r["created_new_tab"] is True
