"""通用 Agent 核心 §三/§五: every browser op goes through the gateway — a cancelled task
never reaches the browser, a cross-task op is blocked, and a trace is recorded."""

from __future__ import annotations

from app.agent import cancellation
from app.browser import operation_gateway as gw


def test_cancelled_task_blocks_op(monkeypatch):
    cancellation.start("t_gw_cancel")
    cancellation.request_cancel("t_gw_cancel")
    called = {"rr": False}
    monkeypatch.setattr("app.browser.runtime_router.execute",
                        lambda op, p: called.__setitem__("rr", True) or {"success": True})
    r = gw.execute("open_url", {"url": "https://youtube.com"}, task_id="t_gw_cancel",
                   task_type="media_play")
    assert r["status"] == gw.CANCELLED
    assert called["rr"] is False                     # never reached the browser


def test_task_type_blocks_cross_task_op(monkeypatch):
    called = {"rr": False}
    monkeypatch.setattr("app.browser.runtime_router.execute",
                        lambda op, p: called.__setitem__("rr", True) or {"success": True})
    r = gw.execute("media_play", {}, task_id="", task_type="social_post")
    assert called["rr"] is False
    assert r.get("gateway_trace", {}).get("status") == gw.BLOCKED


def test_allowed_op_dispatches_and_traces(monkeypatch):
    monkeypatch.setattr("app.browser.runtime_router.execute",
                        lambda op, p: {"success": True, "action": "open_url",
                                       "url": p.get("url")})
    r = gw.execute("open_url", {"url": "https://lvr.land.moi.gov.tw"},
                   task_id="t_ok", task_type="real_price_query")
    assert r["success"] is True
    assert r["gateway_trace"]["status"] == gw.SUCCESS
    assert r["gateway_trace"]["task_id"] == "t_ok"
    assert r["gateway_trace"]["after"]["url"] == "https://lvr.land.moi.gov.tw"
