"""A second 「新增問題」 after typing is a new action, not a duplicate (2026-10-16).

A Google Form had its second question skipped as 「相同動作先前已完成並驗證」 and every
field after it landed one place off. A straight retry is still skipped, and a navigation
or a file write is never done twice in a turn.
"""

from __future__ import annotations

from app.agent import executor, loop
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools import results


def _run(monkeypatch, calls):
    ran = []

    def fake_run_tool(name, args, **kw):
        ran.append((name, dict(args)))
        return results.ok("ok", verified=True, verification_evidence=["page_content_changed"])

    monkeypatch.setattr(executor, "run_tool", fake_run_tool)
    script = [ProviderResponse(tool_calls=[ToolCall(n, a, f"c{i}")]) for i, (n, a) in enumerate(calls)]
    script.append(ProviderResponse(text="好了。"))
    loop.run_tool_loop(ScriptedProvider(script), "幫我做表單", conversation_id="rep-1")
    return ran


ADD = ("browser_click", {"target_ref": "page:0:23", "revision": 3})


def test_the_same_click_after_other_work_runs_again(monkeypatch):
    ran = _run(monkeypatch, [ADD, ("browser_type", {"text": "社區名稱"}), ADD,
                             ("browser_type", {"text": "戶別"})])
    assert [n for n, _ in ran].count("browser_click") == 2


def test_a_straight_retry_is_still_skipped(monkeypatch):
    ran = _run(monkeypatch, [ADD, ADD])
    assert [n for n, _ in ran].count("browser_click") == 1


def test_opening_a_new_tab_twice_is_still_skipped(monkeypatch):
    tab = ("browser_open_new_tab", {"url": "https://forms.new"})
    ran = _run(monkeypatch, [tab, ("browser_type", {"text": "x"}), tab])
    assert [n for n, _ in ran].count("browser_open_new_tab") == 1


def test_going_back_to_a_page_after_other_work_runs(monkeypatch):
    nav = ("browser_navigate", {"url": "https://example.com/results"})
    ran = _run(monkeypatch, [nav, ("browser_click", {"target_ref": "page:0:3"}), nav])
    assert [n for n, _ in ran].count("browser_navigate") == 2


def test_typing_the_same_words_after_enter_is_a_duplicate(monkeypatch):
    q = ("browser_type", {"text": "請分析台灣房市"})
    enter = ("browser_press_key", {"key": "Enter"})
    ran = _run(monkeypatch, [q, enter, q, enter])
    assert [n for n, _ in ran].count("browser_type") == 1


def test_a_skipped_call_is_not_progress():
    from app.agent import loop

    skipped = {"tool": "browser_navigate", "success": True, "executed": False}
    steps = [skipped] * 6
    assert not loop._keeps_making_progress(steps)


def test_looking_again_after_each_action_is_not_a_loop(monkeypatch):
    snap = ("browser_snapshot", {})
    calls = []
    for i in range(7):
        calls += [snap, ("browser_click", {"target_ref": f"page:0:{i}"})]
    ran = _run(monkeypatch, calls)
    assert [n for n, _ in ran].count("browser_snapshot") == 7
    assert [n for n, _ in ran].count("browser_click") == 7


def test_looking_three_times_with_nothing_done_is_a_loop(monkeypatch):
    snap = ("browser_snapshot", {})
    ran = _run(monkeypatch, [snap, snap, snap, snap, snap])
    assert [n for n, _ in ran].count("browser_snapshot") <= 3


def test_a_turn_with_listed_items_left_is_not_done(monkeypatch):
    from app.agent import progress

    monkeypatch.setattr(executor, "run_tool", lambda name, args, **kw: results.ok(
        "ok", verified=True, verification_evidence=["value_read_back"]))
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("browser_type", {"text": "社區名稱"}, "t1")]),
        ProviderResponse(text="表單建好了。"),
        ProviderResponse(text="表單建好了。"),
    ])
    res = loop.run_tool_loop(provider, "幫我做表單，欄位要有社區名稱、戶別、家長電話",
                             conversation_id="rep-items")
    assert res["status"] == progress.PARTIAL
