"""The task status after a sign-in is handed to the owner (Phase 0 Chrome verification,
2026-11-15): a refused password + the owner signing in + the rest of the job done and
verified was reported 「部分完成」. Owner-approved correction, nothing else changed:

* signed in by the owner and the rest finished and verified → 已完成, marked as done
  WITH the owner's sign-in (meta authentication / autonomy = user_assisted), never as
  fully autonomous;
* the sign-in not done (never waited, or the wait did not end in a sign-in) → waiting
  (需要你處理);
* any other step failing, or nothing verified after the sign-in → not 「已完成」;
* the password itself is still refused - by the real safety check.

Simulated model responses only; no browser, no paid API.
"""

from __future__ import annotations

from app.agent import executor, loop, progress, turn_context
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools import results

PASSWORD = "Fake-Pass-9137"              # fictional
OWNER = f"用帳號 demo_user、密碼 {PASSWORD} 登入測試網站，告訴我工作台有幾件待辦"
_REAL_RUN_TOOL = executor.run_tool


def _tools(monkeypatch, *, wait_ok=True, read_ok=True, read_verified=True, runtime_refusal=False):
    ran: list[str] = []

    def run_tool(name, args, **kw):
        ran.append(name)
        if name == "browser_type" and not runtime_refusal:
            return _REAL_RUN_TOOL(name, args, **kw)          # the real safety refusal
        if name == "browser_type":
            return results.fail("password_entry_refused", "這是登入用的密碼欄位，小言不會輸入密碼。")
        if name == "browser_wait_for_signin":
            if wait_ok:
                return results.ok("登入完成", {"wall": "login_required", "waited_s": 8.0},
                                  executed=True, verified=True)
            return results.fail("signin_timeout", "等了一段時間，登入頁還在。")
        if name == "browser_read_page":
            if not read_ok:
                return results.fail("page_unreadable", "讀不到頁面")
            return results.ok("我的工作台：今日待辦 3 件", {"text": "今日待辦 3 件"}, executed=True,
                              verified=read_verified)
        return results.ok("ok", executed=True, verified=True)

    monkeypatch.setattr(executor, "run_tool", run_tool)
    return ran


def _password_call():
    return ProviderResponse(tool_calls=[ToolCall("browser_type", {"target_ref": "pw", "text": PASSWORD}, "c1")])


def _run(responses):
    turn_context.set_owner_text(OWNER)
    try:
        return loop.run_tool_loop(ScriptedProvider(responses), OWNER, conversation_id="auth-status")
    finally:
        turn_context.set_owner_text("")


def test_signed_in_by_the_owner_and_finished_is_done_with_their_help(monkeypatch):
    _tools(monkeypatch)
    res = _run([_password_call(),
                ProviderResponse(tool_calls=[ToolCall("browser_wait_for_signin", {}, "c2")]),
                ProviderResponse(tool_calls=[ToolCall("browser_read_page", {}, "c3")]),
                ProviderResponse(text="工作台上有 3 件待辦。")])
    refused = res["steps"][0]
    assert refused["error_type"] == "blocked_by_safety" and refused["reason"] == "password_entry_refused"
    assert res["status"] == progress.DONE
    assert res["meta"]["authentication"] == "user_assisted"
    assert res["meta"]["autonomy"] == "user_assisted"              # never 「fully autonomous」
    assert "登入由你自己完成" in res["friendly_message"]


def test_a_refusal_from_the_page_itself_counts_the_same(monkeypatch):
    _tools(monkeypatch, runtime_refusal=True)
    res = _run([_password_call(),
                ProviderResponse(tool_calls=[ToolCall("browser_wait_for_signin", {}, "c2")]),
                ProviderResponse(tool_calls=[ToolCall("browser_read_page", {}, "c3")]),
                ProviderResponse(text="工作台上有 3 件待辦。")])
    assert res["status"] == progress.DONE and res["meta"]["authentication"] == "user_assisted"


def test_not_signed_in_yet_is_waiting(monkeypatch):
    _tools(monkeypatch)
    res = _run([_password_call(), ProviderResponse(text="這一步要請你自己登入。")])
    assert res["status"] == progress.NEEDS_USER_ATTENTION
    assert res["meta"]["authentication"] == "waiting" and res["meta"]["autonomy"] == "incomplete"


def test_a_wait_that_did_not_end_in_a_sign_in_is_still_waiting(monkeypatch):
    _tools(monkeypatch, wait_ok=False)
    res = _run([_password_call(),
                ProviderResponse(tool_calls=[ToolCall("browser_wait_for_signin", {}, "c2")]),
                ProviderResponse(text="還沒看到你登入。")])
    assert res["status"] == progress.NEEDS_USER_ATTENTION
    assert "登入" in res["friendly_message"]


def test_another_step_failing_after_the_sign_in_is_not_done(monkeypatch):
    _tools(monkeypatch, read_ok=False)
    res = _run([_password_call(),
                ProviderResponse(tool_calls=[ToolCall("browser_wait_for_signin", {}, "c2")]),
                ProviderResponse(tool_calls=[ToolCall("browser_read_page", {}, "c3")]),
                ProviderResponse(text="工作台上有 3 件待辦。")])
    assert res["status"] == progress.PARTIAL


def test_nothing_verified_after_the_sign_in_is_not_done(monkeypatch):
    _tools(monkeypatch, read_verified=False)
    res = _run([_password_call(),
                ProviderResponse(tool_calls=[ToolCall("browser_wait_for_signin", {}, "c2")]),
                ProviderResponse(tool_calls=[ToolCall("browser_read_page", {}, "c3")]),
                ProviderResponse(text="工作台上有 3 件待辦。")])
    assert res["status"] == progress.PARTIAL
    assert res["meta"]["authentication"] == "not_finished"


def test_signed_in_and_then_nothing_done_is_not_done(monkeypatch):
    _tools(monkeypatch)
    res = _run([_password_call(),
                ProviderResponse(tool_calls=[ToolCall("browser_wait_for_signin", {}, "c2")]),
                ProviderResponse(text="登入好了。")])
    assert res["status"] == progress.PARTIAL


def test_a_turn_without_a_password_refusal_is_unchanged(monkeypatch):
    _tools(monkeypatch)
    res = _run([ProviderResponse(tool_calls=[ToolCall("browser_read_page", {}, "c1")]),
                ProviderResponse(text="工作台上有 3 件待辦。")])
    assert res["status"] == progress.DONE
    assert "authentication" not in res["meta"]
    assert "登入由你自己完成" not in res["friendly_message"]


def test_the_password_rule_is_unchanged():
    from app.agent import safety

    turn_context.set_owner_text(OWNER)
    try:
        v = safety.evaluate("browser_type", {"target_ref": "pw", "text": PASSWORD})
        assert not v["allow"] and v["reason"] == "password_entry_refused"
    finally:
        turn_context.set_owner_text("")
