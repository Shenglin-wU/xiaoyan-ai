"""Sign-in handed over to the owner, then the job goes on (2026-10-22, GitHub item 1)."""

from __future__ import annotations

from app.browser import runtime_router as rr


def _setup(monkeypatch, walls):
    seq = list(walls)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "9"})
    monkeypatch.setattr(rr, "_owner_wall", lambda h: seq.pop(0) if seq else "")
    monkeypatch.setattr(rr.uia, "focus", lambda h: {"foreground": True})
    monkeypatch.setattr(rr.time, "sleep", lambda s: None)


def test_waits_until_the_wall_has_been_gone_twice(monkeypatch):
    _setup(monkeypatch, ["login_required", "login_required", "", "login_required", "", ""])
    reports = []
    r = rr.wait_for_owner_signin(timeout_s=60, report=reports.append)
    assert r["success"] and r["wall"] == "login_required" and reports


def test_no_wall_means_go_straight_on(monkeypatch):
    _setup(monkeypatch, [""])
    r = rr.wait_for_owner_signin(timeout_s=60)
    assert r["success"] and r["note"] == "no_wall"


def test_a_stop_ends_the_wait(monkeypatch):
    _setup(monkeypatch, ["captcha_detected"] * 50)
    r = rr.wait_for_owner_signin(timeout_s=60, is_cancelled=lambda: True)
    assert not r["success"] and r["error_type"] == "cancelled"


def test_a_publish_on_a_sign_in_page_is_sent_to_wait_not_stopped():
    from app.agent import loop
    from app.tools.results import ToolResult

    ctx = {"publish": {"login_required": True}}
    loop._track_publish(ctx, "c", "browser_wait_for_signin", ToolResult(success=True, verified=True))
    assert "login_required" not in ctx["publish"]
    assert "browser_wait_for_signin" in loop._SIGNIN_NUDGE
