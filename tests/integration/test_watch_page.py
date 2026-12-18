"""watch_page / watch_list / watch_remove on a real public page (python.org/about, read only):
the baseline is really read, a check of the unchanged page says nothing, a check of the
page as it would read after a change says what is new, and stopping removes it."""

from __future__ import annotations

from app.agent import executor
from app.routines import watchers
from app.tools import manifest


def test_a_real_page_is_watched_checked_and_stopped():
    made = executor.run_tool("watch_page", {"url": "https://www.python.org/about/", "look_for": "Python",
                                            "every_minutes": 30, "name": "範例網站"})
    assert made.success and made.verified, (made.summary, made.error_message)
    assert "每 30 分鐘" in made.summary and made.data["watcher"]["now"]
    w = watchers._load()[0]
    assert watchers.check(w) is None                       # the same page, read again for real

    def changed(url, timeout=10.0):
        from app.browser import web_read

        page = web_read.read(url, timeout=timeout)
        return {**page, "text": page["text"] + "\nPython notice: new section added"}

    said = watchers.check(w, reader=changed)
    assert said and "new section added" in said

    listed = executor.run_tool("watch_list", {})
    assert listed.success and "範例網站" in listed.summary
    stopped = executor.run_tool("watch_remove", {"match": "範例"})
    assert stopped.success and stopped.verified and watchers.list_watchers() == []
    refused = executor.run_tool("watch_page", {"url": "https://www.python.org/about/", "look_for": "完全不存在的字"})
    assert not refused.success and refused.error_type == "not_on_page"

    manifest.record([{"tool_name": n, "test_name": "test_a_real_page_is_watched_checked_and_stopped",
                      "passed": True} for n in ("watch_page", "watch_list", "watch_remove")])
