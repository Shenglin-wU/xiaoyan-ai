"""通用 Agent 核心 §五: tab_manager records why_not_reused (incl. tab_strip_unreadable),
binds ops to the task, and a cancelled task can't open a tab through the gateway."""

from __future__ import annotations

from app.agent import cancellation
from app.browser import tab_manager as tm

_YT = "https://www.youtube.com/results?search_query=relax"


class Ops:
    def __init__(self, tabs, readable=True):
        self.tabs = tabs
        self.tabs_readable = readable
        self.opened = []

    def read_tabs(self):
        return self.tabs

    def reuse(self, tab, url):
        return {"success": True, "switch_tab_success": True}

    def open_new(self, url):
        self.opened.append(url)
        return {"success": True}


def test_unreadable_strip_records_reason():
    ops = Ops([], readable=False)
    r = tm.open_or_reuse(target_url=_YT, platform="youtube", task_type="media", ops=ops)
    assert r["existing_target_tabs_count"] == "unknown"
    assert r["why_not_reused"] == "tab_strip_unreadable"
    assert r["created_new_tab"] is True


def test_reuse_clears_why_not_reused():
    ops = Ops([{"url": "https://www.youtube.com/watch?v=a", "title": "YouTube",
                "role": "task", "media_playing": True}])
    r = tm.open_or_reuse(target_url=_YT, platform="youtube", task_type="media", ops=ops)
    assert r["reused_existing_tab"] is True and r["why_not_reused"] is None


def test_cancelled_task_blocks_real_open(monkeypatch):
    # the real ops path goes through the gateway; a cancelled task can't open a tab.
    cancellation.start("t_tab_cancel")
    cancellation.request_cancel("t_tab_cancel")
    called = {"rr": False}
    monkeypatch.setattr("app.browser.runtime_router.execute",
                        lambda op, p: called.__setitem__("rr", True) or {"success": True})
    ops = tm._RealOps(handle="H", task_id="t_tab_cancel", task_type="media_play")
    r = ops.open_new(_YT)
    assert r["status"] == "cancelled" and called["rr"] is False


def test_real_reuse_switches_by_tab_ref_or_domain(monkeypatch):
    calls = []

    def fake_execute(op, payload, **kwargs):
        calls.append((op, payload, kwargs))
        return {"success": True}

    monkeypatch.setattr("app.browser.operation_gateway.execute", fake_execute)
    ops = tm._RealOps(handle="H", task_id="t_fb", task_type="social_post")
    r = ops.reuse({"tab_ref": "uia-tab:2", "probable_domain": "facebook.com",
                   "title": "Facebook"}, "https://www.facebook.com/")
    assert r["switch_tab_success"] is True
    assert calls[0][0] == "switch_tab"
    assert calls[0][1]["tab_ref"] == "uia-tab:2"
    assert calls[0][1]["domain"] == "facebook.com"
    assert "title" not in calls[0][1]
    assert "url" not in calls[0][1]
