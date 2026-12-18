"""通用 Web Agent §三 (整合層): consecutive YouTube media tasks reuse the existing tab —
especially a PLAYING YouTube tab — instead of opening new tabs. Driven through the real
tab_manager + tab_reuse_policy with injected tabs.
"""

from __future__ import annotations

from app.browser import tab_manager as tm

_YT = "https://www.youtube.com/results?search_query=relax"


class Ops:
    def __init__(self, tabs):
        self.tabs = tabs
        self.opened = []
        self.reused = []

    def read_tabs(self):
        return self.tabs

    def reuse(self, tab, url):
        self.reused.append(tab.get("title"))
        return {"success": True, "switch_tab_success": True}

    def open_new(self, url):
        self.opened.append(url)
        return {"success": True}


def test_reuse_playing_youtube_tab():
    tabs = [{"url": "https://www.youtube.com/watch?v=a", "title": "2026音樂 - YouTube",
             "role": "task", "media_playing": True}]
    r = tm.open_or_reuse(target_url=_YT, platform="youtube", task_type="media", ops=Ops(tabs))
    assert r["reused_existing_tab"] is True and r["created_new_tab"] is False


def test_does_not_add_third_youtube_tab():
    tabs = [{"url": "https://www.youtube.com/a", "title": "YouTube", "role": "task"},
            {"url": "https://www.youtube.com/b", "title": "YouTube", "role": "task",
             "media_playing": True}]
    ops = Ops(tabs)
    r = tm.open_or_reuse(target_url=_YT, platform="youtube", task_type="media", ops=ops)
    assert r["duplicate_tabs_detected"] is True
    assert r["reused_existing_tab"] is True and ops.opened == []   # no new YouTube tab


def test_does_not_overwrite_non_youtube_tab():
    tabs = [{"url": "https://docs.google.com/x", "title": "草稿 - Google Docs",
             "role": "task", "has_draft": True}]
    ops = Ops(tabs)
    r = tm.open_or_reuse(target_url=_YT, platform="youtube", task_type="media", ops=ops)
    assert r["created_new_tab"] is True            # opened a YouTube tab, left Docs alone
