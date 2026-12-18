"""One work window per task, and an unconfirmed account said as unconfirmed (2026-12-04).

The Page creation-form live run: social_accounts opened the task's work window, read the
feed for the account in a NEW tab there, and - the task having had no window before it -
closed that window when its own read was done. The task went on: its next step found no
window, opened a second work window, and that one was left open at the end. The reply said
「已登入你的個人 Facebook 帳號」 while the account had not been confirmed.

Real runtime router, work window, social_accounts and loop; Windows, Chrome, Facebook and the
model are stand-ins (the Desk of test_work_window_before_owner_window, a scripted model).
"""

from __future__ import annotations

import uuid

import pytest

from app.agent import executor, loop, progress, turn_context
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.browser import job_window, runtime_router as rr, task_binding, window_choice, work_window
from app.tools import results
from tests.unit.test_work_window_before_owner_window import OURS, TASK, Desk

PAGES = "https://www.facebook.com/pages/?category=your_pages"


@pytest.fixture(autouse=True)
def _clean():
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    yield
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    turn_context.set_owner_text("")


def _open_the_work_window(monkeypatch):
    desk = Desk(monkeypatch)
    turn_context.set_owner_text(TASK)
    out = rr.open_in_own_work_window(PAGES)
    assert out["success"] and work_window.of(task_binding.task_key())["handle"] == OURS
    return desk


def test_the_account_check_reads_the_own_profile_in_the_same_tab_and_keeps_the_window(monkeypatch):
    from app.safety import action_authorization as aa
    from app.social import identity, pages
    from app.tools import social

    _open_the_work_window(monkeypatch)
    me = task_binding.task_key()
    reads = []
    monkeypatch.setattr(pages, "open_and_read", lambda url, **kw: (reads.append((url, kw)), {
        "ok": True, "text": "你管理的粉絲專頁", "controls": []})[1])
    monkeypatch.setattr(pages, "read_here", lambda **kw: (reads.append(("read_here", kw)), {
        "ok": True, "text": "你管理的粉絲專頁", "controls": []})[1])          # read again, same tab
    monkeypatch.setattr(social, "PAGE_SETTLE_S", 0.0)
    monkeypatch.setattr(rr, "page_controls", lambda: [{"role": "link", "name": "你的個人檔案"}])
    monkeypatch.setattr(aa, "confirmed", lambda p: [])
    monkeypatch.setattr(identity, "remember_pages", lambda p, n, *_a, **_k: pytest.fail("kept without a confirmed account"))
    closed = []
    monkeypatch.setattr(job_window, "close_window", lambda h, **k: closed.append(h) or True)
    out = social._accounts({"platform": "facebook"})
    assert out.success and out.data["account"]["status"] == "unknown"
    assert reads[1] == ("https://www.facebook.com/me", {"same_tab": True})    # same tab, no new one
    assert closed == [] and work_window.of(me)["handle"] == OURS and not work_window.lost(me)


def test_a_lost_work_window_stops_the_request_no_second_window_and_none_of_the_owners(monkeypatch):
    desk = _open_the_work_window(monkeypatch)
    me = task_binding.task_key()
    work_window._WINDOWS.pop(me)                     # the window went away mid-request
    task_binding.unbind(me)
    assert work_window.lost(me)
    opened_before = [e for e in desk.events if e[0] == "open_work_window"]
    out = rr.open_in_own_work_window(PAGES)
    assert not out["success"] and out["error_type"] == "work_window_lost"
    assert [e for e in desk.events if e[0] == "open_work_window"] == opened_before   # no second window
    monkeypatch.setattr(rr, "_choose_window_for_new_task", lambda me: pytest.fail("chose a window"))
    got = rr._ensure_normal_window()
    assert not got["ok"] and got["reason"] == "work_window_lost"
    assert desk.touched_owner() == []
    out = rr._uia_direct("get_current_url", {})
    assert not out["success"] and out["error_type"] == "work_window_lost"


def test_a_new_request_starts_without_the_last_ones_window(monkeypatch):
    _open_the_work_window(monkeypatch)
    me = task_binding.task_key()
    work_window._WINDOWS.pop(me)
    task_binding.unbind(me)
    assert work_window.lost(me)
    work_window.new_request(me)
    task_binding.new_request(me)
    assert not work_window.lost(me)


def test_cleanup_at_the_end_closes_only_a_window_of_its_own_tabs(monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    _open_the_work_window(monkeypatch)
    me = task_binding.task_key()
    closed = []
    monkeypatch.setattr(job_window, "close_window", lambda h, **k: closed.append(h) or True)
    monkeypatch.setattr(bridge, "tab_items_for_window",
                        lambda h: {"elements": [{"selected": True, "tab_id": "t1"}, {"tab_id": "owner-added"}]})
    out = work_window.close_for_task(me)
    assert not out["closed"] and out["reason"] == "holds_a_tab_not_ours" and closed == []
    assert (out["tabs"], out["ours"]) == (2, 1)
    assert not rr.open_in_own_work_window(PAGES)["success"]          # not again in the same request
    work_window.new_request(me)
    task_binding.new_request(me)
    desk = _open_the_work_window(monkeypatch)
    monkeypatch.setattr(bridge, "tab_items_for_window", lambda h: {"elements": [{"selected": True, "tab_id": "t1"}]})
    assert work_window.close_for_task(me)["closed"] and ("close", OURS) in desk.events


# ── the reply about an account nobody confirmed ───────────────────────────────────
def _loop(monkeypatch, script):
    def run_tool(name, args, **kw):
        return results.ok("讀到的粉絲專頁：（清單裡沒有粉絲專頁）。畫面上看不出現在登入的是哪個帳號。這份清單還沒記成你的粉專。",
                          {"platform": "facebook", "pages_unconfirmed": [], "account": {"status": "unknown"}},
                          executed=True, verified=False)

    monkeypatch.setattr(executor, "run_tool", run_tool)
    try:
        return loop.run_tool_loop(ScriptedProvider(script), "看我管理哪些粉絲專頁",
                                  conversation_id="acct-" + uuid.uuid4().hex)
    finally:
        turn_context.set_owner_text("")


ACCOUNTS = ProviderResponse(tool_calls=[ToolCall("social_accounts", {"action": "list"}, "s1")])


def test_a_reply_that_calls_it_the_owners_account_is_sent_back(monkeypatch):
    env = _loop(monkeypatch, [ACCOUNTS, "已登入你的個人 Facebook 帳號。目前沒有運作中的粉專。",
                              "Facebook 已登入，但尚未確認帳號身分。目前沒有運作中的粉專。"])
    assert env["status"] == progress.PARTIAL
    assert env["friendly_message"].startswith("Facebook 已登入，但尚未確認帳號身分")
    assert "你的個人 Facebook 帳號" not in env["friendly_message"]


def test_one_that_still_says_so_gets_the_status_first(monkeypatch):
    claim = "已登入你的個人 Facebook 帳號。目前沒有運作中的粉專。"
    env = _loop(monkeypatch, [ACCOUNTS, claim, claim])
    assert env["friendly_message"].startswith("Facebook 已登入，但尚未確認帳號身分。")
    assert env["status"] == progress.PARTIAL


def test_a_plain_report_gets_the_status_note(monkeypatch):
    env = _loop(monkeypatch, [ACCOUNTS, "目前沒有運作中的粉專，有兩個已停用。"])
    assert "Facebook 已登入，但尚未確認帳號身分" in env["friendly_message"]
    assert env["status"] == progress.PARTIAL
