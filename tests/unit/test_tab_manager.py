"""通用 Web Agent §七: generic tab reuse — reuse a safe matching tab instead of opening
a new one every time; record the §7.3 trace. Site-agnostic (YouTube is the scenario)."""

from __future__ import annotations

from app.browser import tab_manager as tm


class Ops:
    def __init__(self, tabs):
        self.tabs = tabs
        self.reused = []
        self.opened = []

    def read_tabs(self):
        return self.tabs

    def reuse(self, tab, url):
        self.reused.append((tab.get("title"), url))
        return {"success": True}

    def open_new(self, url):
        self.opened.append(url)
        return {"success": True}


_YT = "https://www.youtube.com/results?search_query=relax"


def test_reuses_existing_youtube_tab():
    ops = Ops([{"url": "https://www.youtube.com/watch?v=abc", "title": "YouTube",
                "role": "task"}])
    r = tm.open_or_reuse(target_url=_YT, platform="youtube", task_type="media", ops=ops)
    assert r["reused_existing_tab"] is True and r["created_new_tab"] is False
    assert r["existing_target_tabs_count"] == 1
    assert ops.opened == []                       # did NOT open a new tab


def test_opens_new_when_no_youtube_tab():
    ops = Ops([{"url": "https://www.google.com", "title": "Google", "role": "task"}])
    r = tm.open_or_reuse(target_url=_YT, platform="youtube", task_type="media", ops=ops)
    assert r["created_new_tab"] is True and r["reused_existing_tab"] is False
    assert ops.opened == [_YT]


def test_duplicate_tabs_detected():
    ops = Ops([{"url": "https://www.youtube.com/a", "title": "YouTube", "role": "task"},
               {"url": "https://www.youtube.com/b", "title": "YouTube", "role": "task"}])
    r = tm.open_or_reuse(target_url=_YT, platform="youtube", task_type="media", ops=ops)
    assert r["duplicate_tabs_detected"] is True
    assert r["existing_target_tabs_count"] == 2


def test_protected_control_tab_not_reused():
    ops = Ops([{"url": "http://127.0.0.1:8800/", "title": "小言AI", "role": "control"}])
    r = tm.open_or_reuse(target_url=_YT, platform="youtube", task_type="media", ops=ops)
    assert r["created_new_tab"] is True            # control tab never reused


def test_playing_tab_not_overwritten():
    ops = Ops([{"url": "https://www.youtube.com/watch?v=x", "title": "YouTube",
                "role": "task", "media_playing": True}])
    # a NON-media task must not navigate over a playing tab -> open new (conservative).
    r = tm.open_or_reuse(target_url=_YT, platform="youtube", task_type="", ops=ops)
    assert r["action"] == "open_new"
    # but a SAME-platform MEDIA task reuses its own playing tab (play the next song).
    r2 = tm.open_or_reuse(target_url=_YT, platform="youtube", task_type="media", ops=ops)
    assert r2["action"] == "reuse"


def test_missing_success_evidence_is_not_treated_as_opened():
    ops = Ops([])
    ops.open_new = lambda _url: {}
    r = tm.open_or_reuse(target_url=_YT, platform="youtube",
                         task_type="media", ops=ops)
    assert r["success"] is False
    assert r["created_new_tab"] is False
