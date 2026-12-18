"""通用 Agent 核心 §五: once a task is locked to its official page, runtime_router refuses
an open_url/navigate to any unrelated source (enforced for EVERY path, incl. the LLM
loop) and records the blocked url. Same-site navigation is still allowed."""

from __future__ import annotations

from app.agent import cancellation
from app.browser import official_page_lock as opl


_LVR = "https://lvr.land.moi.gov.tw/"


def test_lock_allows_same_site_blocks_others():
    opl.lock("t_lock_1", _LVR)
    try:
        assert opl.allows("t_lock_1", "https://lvr.land.moi.gov.tw/SERVICE") is True
        assert opl.allows("t_lock_1", "https://www.rakuya.com.tw/x") is False
        assert opl.allows("t_lock_1", "https://data.gov.tw/y") is False
        assert opl.allows("t_lock_1", "about:blank") is True
    finally:
        opl.unlock("t_lock_1")


def test_check_open_records_blocked():
    opl.lock("t_lock_2", _LVR)
    try:
        g = opl.check_open("https://www.rakuya.com.tw/sell", task_id="t_lock_2")
        assert g["allowed"] is False and g["blocked_by"] == "official_page_lock"
        assert g["locked_task_url"] == _LVR
        assert "https://www.rakuya.com.tw/sell" in opl.blocked_urls("t_lock_2")
    finally:
        opl.unlock("t_lock_2")


def test_runtime_router_enforces_lock(monkeypatch):
    from app.browser import runtime_router as rr
    cancellation.set_active("t_lock_rr")
    opl.lock("t_lock_rr", _LVR)
    called = {"served": False}
    monkeypatch.setattr(rr, "_existing_uia_execute",
                        lambda a, p: called.__setitem__("served", True) or {"success": True})
    monkeypatch.setattr(rr, "runtime_mode", lambda: "existing_uia")
    try:
        r = rr.execute("open_url", {"url": "https://www.rakuya.com.tw/x"})
        assert r["error_type"] == "official_page_lock"
        assert called["served"] is False                 # never reached the browser
        # same-site is allowed through.
        ok = rr.execute("open_url", {"url": "https://lvr.land.moi.gov.tw/Q"})
        assert ok.get("success") is True
    finally:
        opl.unlock("t_lock_rr")
        cancellation.set_active(None)


def test_unlock_releases():
    opl.lock("t_lock_3", _LVR)
    opl.unlock("t_lock_3")
    assert opl.is_locked("t_lock_3") is False
    assert opl.allows("t_lock_3", "https://anything.com") is True
