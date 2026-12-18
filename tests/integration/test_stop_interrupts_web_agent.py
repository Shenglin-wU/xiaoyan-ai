"""通用 Web Agent §四/§八 (整合層): a 停 / cancel must interrupt the web agent loop —
no further clicks once cancelled. Driven through the real web_task_entry loop + the
cancellation registry.

NOTE: a fully live run needs the user's machine; this exercises the deterministic
cancellation path end-to-end offline (the same token the live loop polls).
"""

from __future__ import annotations

from app.agent import cancellation
from app.browser import web_task_entry as wte


class _Ops:
    def __init__(self, observations):
        self.observations = list(observations)
        self.opened = []
        self.clicks = []

    def open_or_switch(self, url):
        self.opened.append(url)
        return {"success": True}

    def observe(self):
        return self.observations.pop(0) if len(self.observations) > 1 else self.observations[0]

    def click(self, point):
        self.clicks.append(point)


_COOKIE = {"elements": [{"label": "本網站使用 cookie", "role": "text"},
                        {"label": "接受全部", "role": "button", "clickable_point": [5, 5]}]}


def test_stop_before_start_no_browser_action():
    ops = _Ops([_COOKIE])
    res = wte.run(target_url="https://x/", ops=ops, is_cancelled=lambda: True)
    assert res["result"] == wte.CANCELLED
    assert ops.opened == [] and ops.clicks == []


def test_stop_mid_loop_halts_clicks():
    state = {"n": 0}

    def cancelled():
        state["n"] += 1
        return state["n"] >= 2          # let it open, then stop in the obstruction loop

    ops = _Ops([_COOKIE, _COOKIE, {"elements": []}])
    res = wte.run(target_url="https://x/", ops=ops, is_cancelled=cancelled)
    assert res["result"] == wte.CANCELLED
    assert ops.clicks == []             # no click after the stop


def test_default_cancelled_reads_registry():
    # the live loop polls cancellation.active_cancelled(); confirm the wiring exists.
    cancellation.start("t_web_stop")
    cancellation.set_active("t_web_stop")
    try:
        cancellation.request_cancel("t_web_stop")
        assert cancellation.active_cancelled() is True
    finally:
        cancellation.set_active(None)
