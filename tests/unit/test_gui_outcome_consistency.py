"""Every page input ends in one structured outcome (2026-11-30, the repairs after the second
held-out GUI run: 6 name-based presses inside browser_steps came back with no outcome state,
H12's replaced status line read as 「no change」, H02's stored value read back as 「not taken」,
and the per-character focus guard was never reached because the fill stopped earlier).

Offline: every UIA object, key and click is a stand-in; nothing touches the desktop. The
sealed held-out set is never loaded here - these are regression tests of the causes, not of
the cases.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.browser import action_outcome as ao
from app.browser import existing_browser_executor as ebx
from app.browser import runtime_router as rr
from app.browser import windows_uia_bridge as bridge
from app.desktop.drivers import keyboard
from app.runtime import input_gate
from app.tools import browser as bt
from app.tools import registry
from app.tools.results import ToolResult

registry.ensure_loaded()


@pytest.fixture(autouse=True)
def _fresh_gate():
    input_gate.reset_for_tests()
    yield
    input_gate.reset_for_tests()
    import gc

    gc.collect()


# ---- the one outcome structure ------------------------------------------------------------
def test_sent_is_not_success_and_changed_is_not_success():
    sent = ao.of({"success": True, "executed": True}, kind="key")
    assert sent["state"] == ao.UNCERTAIN and sent["dispatched"] is True and not sent["confirmed"]
    changed = ao.of({"success": True, "verified": True}, kind="click", verified_means="changed")
    assert changed["state"] == ao.STATE_CHANGED and not ao.is_success(changed)
    read_back = ao.of({"success": True, "verified": True}, kind="type")
    assert read_back["state"] == ao.CONFIRMED_SUCCESS and read_back["confirmed"]


def test_a_result_that_never_sent_anything_is_not_dispatched():
    o = ao.of({"success": False, "error_type": "target_not_reachable"})
    assert o == {"state": ao.NOT_DISPATCHED, "dispatched": False, "confirmed": False, "why": "target_not_reachable"}
    assert ao.of({"success": False, "needs_confirmation": True})["state"] == ao.NOT_DISPATCHED


def test_a_failure_after_input_is_uncertain_and_a_refused_read_back_is_failed():
    part = ao.of({"success": False, "chars": 3, "partial": True, "error_type": "focus_moved_within_page"})
    assert part["state"] == ao.UNCERTAIN and part["dispatched"] == "partial"
    refused = ao.of({"success": False, "executed": True, "error_type": "value_verification_failed"})
    assert refused["state"] == ao.CONFIRMED_FAILED and refused["dispatched"] is True


def test_an_outcome_the_action_measured_is_kept():
    given = ao.make(ao.CONFIRMED_FAILED, dispatched=True, why="page_reports_failure", path="uia_invoke")
    assert ao.of({"success": True, "verified": True, "outcome": given}) is given


def test_a_batch_is_as_good_as_its_worst_step():
    ok = ao.make(ao.CONFIRMED_SUCCESS, dispatched=True)
    assert ao.worst([ok, ok])["state"] == ao.CONFIRMED_SUCCESS
    assert ao.worst([ok, ao.make(ao.STATE_CHANGED, dispatched=True)])["state"] == ao.STATE_CHANGED
    mixed = ao.worst([ok, ao.make(ao.NOT_DISPATCHED, dispatched=False)])
    assert mixed["state"] == ao.NOT_DISPATCHED and mixed["dispatched"] == "partial"
    assert ao.worst([])["state"] == ao.NOT_DISPATCHED


# ---- every input tool, through its registered handler -----------------------------------
def _runtime(monkeypatch, result: dict):
    monkeypatch.setattr(bt.runtime_router, "execute", lambda *a, **k: dict(result))


@pytest.mark.parametrize("tool,args,runtime,state", [
    ("browser_type", {"target_ref": "page:0:1#2", "text": "abc"},
     {"success": True, "verified": True, "actual_value": "abc"}, ao.CONFIRMED_SUCCESS),
    # A result that does not say it read the field back used to be called verified.
    ("browser_type", {"target_ref": "page:0:1#2", "text": "abc"}, {"success": True}, ao.UNCERTAIN),
    ("browser_type", {"target_ref": "page:0:1#2", "text": "abc"},
     {"success": False, "error_type": "value_verification_failed", "executed": True}, ao.CONFIRMED_FAILED),
    ("browser_type", {"target_ref": "page:0:1#2", "text": "abc"},
     {"success": False, "error_type": "editable_target_not_found"}, ao.NOT_DISPATCHED),
    ("browser_type", {"text": "abc"}, {"success": True, "verified": False, "chars": 3}, ao.UNCERTAIN),
    ("browser_type", {"text": "abc"}, {"success": True, "verified": True, "chars": 3}, ao.CONFIRMED_SUCCESS),
    ("browser_type", {"text": "abcdef"},
     {"success": False, "error_type": "focus_moved_within_page", "chars": 2, "partial": True}, ao.UNCERTAIN),
    ("browser_press_key", {"key": "Enter"},
     {"success": True, "key": "Enter", "prev_url": "https://a/", "current_url": "https://a/b"}, ao.STATE_CHANGED),
    ("browser_press_key", {"key": "Tab"},
     {"success": True, "key": "Tab", "prev_url": "https://a/", "current_url": "https://a/"}, ao.UNCERTAIN),
    ("browser_select_option", {"target_ref": "page:0:1#3", "label": "B"},
     {"success": True, "verified": True, "selected": "B"}, ao.CONFIRMED_SUCCESS),
    ("browser_select_option", {"target_ref": "page:0:1#3", "label": "B"},
     {"success": True, "verified": False, "selected": ""}, ao.UNCERTAIN),
    ("browser_select_option", {"target_ref": "page:0:1#3", "label": "Z"},
     {"success": False, "error_type": "option_not_found"}, ao.NOT_DISPATCHED),
    ("browser_click", {"target_ref": "page:0:1#4"},
     {"success": True, "verified": True, "page_changed": True}, ao.STATE_CHANGED),
    ("browser_click", {"target_ref": "page:0:1#4"},
     {"success": False, "error_type": "target_not_reachable"}, ao.NOT_DISPATCHED),
])
def test_every_input_tool_reports_one_outcome(monkeypatch, tool, args, runtime, state):
    _runtime(monkeypatch, runtime)
    r = registry.get(tool).handler(registry.get(tool).payload_mapper(args))
    out = (r.data or {}).get("outcome")
    assert isinstance(out, dict) and out["state"] == state, (tool, out)
    assert out["dispatched"] in (True, False, "partial")
    assert r.verified is (state == ao.CONFIRMED_SUCCESS)      # verified means application-confirmed


def test_a_press_keeps_the_outcome_it_measured(monkeypatch):
    failed = ao.make(ao.CONFIRMED_FAILED, dispatched=True, path="uia_invoke", why="page_reports_failure",
                     failure_text="計算失敗")
    _runtime(monkeypatch, {"success": True, "verified": False, "outcome": failed, "page_changed": True})
    r = registry.get("browser_click").handler({"target_ref": "page:0:1#4"})
    assert r.data["outcome"] is failed and not r.verified and "失敗" in r.summary


def test_the_publish_verdict_keeps_its_own_key_and_gains_the_outcome():
    verified = ToolResult(success=True, summary="published", executed=True, verified=True,
                          data={"publication": "published"})
    r = bt.settled(verified, "commit")
    assert r.data["publication"] == "published" and r.data["outcome"]["state"] == ao.CONFIRMED_SUCCESS
    pressed = ToolResult(success=False, summary="unverified", executed=True, verified=False,
                         error_type="publish_unverified", data={"publication": "unverified"})
    out = bt.settled(pressed, "commit").data["outcome"]
    assert out["state"] == ao.UNCERTAIN and out["dispatched"] is True      # pressed, never pressed again


def test_every_input_tool_is_registered_with_the_outcome_wrapper():
    for name in ("browser_navigate", "browser_click", "browser_commit_action", "browser_click_candidate",
                 "browser_upload_image", "browser_upload_file", "browser_play_media", "browser_click_visual_target",
                 "browser_open_new_tab", "browser_switch_tab", "browser_close_tab", "browser_type",
                 "browser_press_key", "browser_select_option", "browser_set_field", "browser_steps",
                 "browser_open_my_profile"):
        h = registry.get(name).handler
        names = []
        while h is not None:
            names.append(getattr(h, "__qualname__", ""))
            h = getattr(h, "__wrapped__", None)
        assert any("_with_outcome" in n for n in names), name


# ---- browser_steps: rows and the batch ----------------------------------------------------
def _steps_with(monkeypatch, results: list[ToolResult], *, named=False):
    calls = iter(results)
    monkeypatch.setattr(registry, "dispatch", lambda tool, call: next(calls))
    if named:
        monkeypatch.setattr(bt, "_snapshot", lambda p: ToolResult(success=True, summary="read"))
        monkeypatch.setattr(bt, "_find_named", lambda call, do: ({**call, "target_ref": "page:0:1#9"}, None))
        from app.agent import safety

        monkeypatch.setattr(safety, "evaluate", lambda *a, **k: {"allow": True})


def _press(state: str, dispatched=True) -> ToolResult:
    return ToolResult(success=True, summary="pressed", executed=True, verified=state == ao.CONFIRMED_SUCCESS,
                      data={"outcome": ao.make(state, dispatched=dispatched, path="uia_invoke")})


def test_a_press_by_name_inside_steps_keeps_its_outcome(monkeypatch):
    # The held-out run's six name-based presses: confirmed by the page, reported with no state.
    _steps_with(monkeypatch, [_press(ao.CONFIRMED_SUCCESS)], named=True)
    r = registry.get("browser_steps").handler({"steps": [{"do": "click", "target_name": "重新整理"}]})
    row = r.data["steps"][0]
    assert row["outcome"]["state"] == ao.CONFIRMED_SUCCESS and row["verified"] is True
    assert r.data["outcome"]["state"] == ao.CONFIRMED_SUCCESS and r.verified


def test_every_step_row_and_the_batch_carry_an_outcome(monkeypatch):
    typed = ToolResult(success=True, summary="typed", executed=True, verified=True,
                       data={"outcome": ao.make(ao.CONFIRMED_SUCCESS, dispatched=True, path="uia_value")})
    _steps_with(monkeypatch, [typed, _press(ao.STATE_CHANGED)])
    r = registry.get("browser_steps").handler({"steps": [
        {"do": "type", "target_ref": "page:0:1#2", "text": "abc"},
        {"do": "click", "target_ref": "page:0:1#4"}]})
    states = [row["outcome"]["state"] for row in r.data["steps"]]
    assert states == [ao.CONFIRMED_SUCCESS, ao.STATE_CHANGED]
    assert r.data["outcome"]["state"] == ao.STATE_CHANGED and r.verified is False
    assert "不用重做" not in r.summary and "第 2 步" in r.summary


def test_a_step_that_never_ran_is_not_dispatched(monkeypatch):
    _steps_with(monkeypatch, [], named=True)
    monkeypatch.setattr(bt, "_find_named", lambda call, do: (call, {"why": "not_found"}))
    monkeypatch.setattr(bt, "_named_step_refusal", lambda missing, wanted: ("target_not_found", "找不到"))
    r = registry.get("browser_steps").handler({"steps": [{"do": "click", "target_name": "匯入"}]})
    assert not r.success and r.data["steps"][0]["outcome"]["state"] == ao.NOT_DISPATCHED
    assert r.data["outcome"]["state"] == ao.NOT_DISPATCHED and r.data["outcome"]["dispatched"] is False


def test_a_step_result_without_an_outcome_is_given_one(monkeypatch):
    bare = ToolResult(success=True, summary="clicked", executed=True, verified=True)   # a page change only
    _steps_with(monkeypatch, [bare])
    r = registry.get("browser_steps").handler({"steps": [{"do": "click", "target_ref": "page:0:1#4"}]})
    assert r.data["steps"][0]["outcome"]["state"] == ao.STATE_CHANGED and not r.verified


# ---- H12: a short status line replaced is a change ----------------------------------------
def test_a_status_line_replaced_by_a_short_word_is_a_change():
    before = frozenset({("button", "產生月報", 1), ("text", "就緒", 1)})
    after = frozenset({("button", "產生月報", 1), ("text", "已完成", 1)})
    assert rr._page_changed(before, after, new_words_count=True)            # pressed through UIA
    assert not rr._page_changed(before, after)                              # a mouse press: maybe a tooltip
    added = rr._added_words(before, after)
    out = rr.click_outcome(changed=True, cursor_in=False, added=added, expect_text="月報已產生")
    assert out["state"] == ao.STATE_CHANGED                                 # changed; never success


def test_a_label_shown_again_is_not_new_words():
    before = frozenset({("button", "建立", 1)})
    assert not rr._page_changed(before, before | {("text", "建立", 1)}, new_words_count=True)
    assert not rr._page_changed(before, before | {("tooltip", "按這裡建立", 1)}, new_words_count=True)


# ---- H02: a value stored a moment later is read back, never written again ----------------
class _Pattern:
    def __init__(self, values):
        self.values, self.sets = list(values), []

    @property
    def CurrentValue(self):
        return self.values.pop(0) if len(self.values) > 1 else self.values[0]

    def SetValue(self, v):
        self.sets.append(v)


def _clock():
    t = {"now": 0.0}
    return (lambda: t["now"]), (lambda s: t.__setitem__("now", t["now"] + s))


def test_a_value_that_shows_a_moment_later_is_read_back():
    p = _Pattern(["", "", "星辰測試工作室"])
    clock, sleep = _clock()
    assert bridge._read_back(p, "星辰測試工作室", clock=clock, sleep=sleep) == "星辰測試工作室"
    assert p.sets == []                                                     # only read, never written again


def test_a_value_that_never_shows_is_not_taken_after_the_wait():
    p = _Pattern(["舊的"])
    clock, sleep = _clock()
    assert bridge._read_back(p, "新的", wait_s=1.0, clock=clock, sleep=sleep) == "舊的"


def _fill_ready(monkeypatch, set_value_result):
    target = {"source": "uia", "ref": "page:0:1#5", "role": "edit", "name": "公司", "runtime_id": "A"}
    monkeypatch.setitem(rr._OBS, "fused_elements", [target])
    monkeypatch.setattr(rr, "_revision_of", lambda p: 5)
    monkeypatch.setattr(rr, "_ref_still_means", lambda rev, ref: True)
    monkeypatch.setattr(rr.uia, "focus", lambda h: {"foreground": True})
    monkeypatch.setattr(rr.uia, "verify_foreground", lambda h: {"foreground": True})
    monkeypatch.setattr(bridge, "set_page_element_value", lambda h, t, text: dict(set_value_result))


def test_a_written_value_read_back_as_something_else_is_failed_not_unsent(monkeypatch):
    _fill_ready(monkeypatch, {"success": False, "error": "value_verification_failed", "focus_on_target": False,
                              "value_sent": True, "actual_value": "舊", "runtime_id": "A"})
    r = rr._fill_target("900", {"target_ref": "page:0:1#5", "text": "新", "revision": 5})
    assert not r["success"] and r["outcome"]["state"] == ao.CONFIRMED_FAILED
    assert r["outcome"]["dispatched"] is True and r["outcome"]["path"] == "uia_value"


def test_a_field_never_written_is_not_dispatched(monkeypatch):
    _fill_ready(monkeypatch, {"success": False, "error": "editable_target_not_available"})
    r = rr._fill_target("900", {"target_ref": "page:0:1#5", "text": "新", "revision": 5})
    assert r["outcome"]["state"] == ao.NOT_DISPATCHED and r["outcome"]["dispatched"] is False


def test_a_value_written_and_read_back_is_confirmed(monkeypatch):
    _fill_ready(monkeypatch, {"success": True, "verified": True, "actual_value": "新", "value_sent": True})
    r = rr._fill_target("900", {"target_ref": "page:0:1#5", "text": "新", "revision": 5})
    assert r["outcome"]["state"] == ao.CONFIRMED_SUCCESS and r["outcome"]["path"] == "uia_value"


# ---- the per-character focus guard, reached through the real fill path ------------------
@pytest.fixture
def keys(monkeypatch):
    real = keyboard._structs
    sent = {"n": 0}

    def send_input(n, arr, size):
        sent["n"] += 1
        return n

    def fake():
        c, inp, kb, _u = real()
        return c, inp, kb, SimpleNamespace(SendInput=send_input, GetForegroundWindow=lambda: 900,
                                           GetAncestor=lambda h, f: 900)

    monkeypatch.setattr(keyboard, "_structs", fake)
    monkeypatch.setattr(keyboard, "_AVAILABLE", True)
    monkeypatch.setattr(keyboard, "_front_is", lambda u, w: True)
    return sent


@pytest.fixture
def field(monkeypatch, keys):
    """A rich field that ignores a written value but takes the cursor: the fill has to type it
    character by character. `moved_after` characters in, the page moves the focus to B."""
    state = {"focus": "A", "moved_after": None, "typed": 0, "values": {"A": "", "B": ""}, "pressed": []}
    monkeypatch.setattr(bridge, "focused_value", lambda w: {"available": True, "role": "edit", "password": False})
    monkeypatch.setattr(bridge, "focused_identity",
                        lambda w: {"available": True, "runtime_id": state["focus"]} if state["focus"]
                        else {"available": False, "reason": "no_focused_element"})

    def focus_is(w, rid):
        if state["moved_after"] is not None and state["typed"] >= state["moved_after"]:
            state["focus"] = "B"
        return "" if state["focus"] == rid else "focus_moved"

    monkeypatch.setattr(bridge, "focus_is", focus_is)
    real_dispatch = input_gate.dispatch

    def counting(kind, detail, fn, **kw):
        if kind == "key_text":
            state["typed"] += 1
            state["values"][state["focus"]] += "x"
        return real_dispatch(kind, detail, fn, **kw)

    monkeypatch.setattr(input_gate, "dispatch", counting)
    monkeypatch.setattr(keyboard, "press_key", lambda k: state["pressed"].append(k) or True)
    monkeypatch.setattr(bridge, "value_of", lambda h, rid: {"available": True, "value": state["values"].get(rid, "")})
    _fill_ready(monkeypatch, {"success": False, "error": "value_pattern_unavailable",
                              "focus_on_target": True, "runtime_id": "A"})
    return state


def test_focus_moved_mid_word_stops_the_typing_through_the_fill(field):
    field["moved_after"] = 3
    r = rr._fill_target("900", {"target_ref": "page:0:1#5", "text": "王小明測試資料甲", "revision": 5})
    assert not r["success"] and r["error_type"] == "focus_moved_within_page"
    assert field["typed"] == 3 and field["values"]["B"] == ""               # nothing went into B
    o = r["outcome"]
    assert o["state"] == ao.UNCERTAIN and o["dispatched"] == "partial" and o["path"] == "keyboard"
    assert o["chars_sent"] == 3 and r["executed"] is True


def test_focus_gone_before_the_first_character_sends_nothing(field):
    field["moved_after"] = 0
    r = rr._fill_target("900", {"target_ref": "page:0:1#5", "text": "abc", "revision": 5})
    assert field["typed"] == 0 and r["outcome"]["state"] == ao.NOT_DISPATCHED


def test_typed_to_the_end_and_read_back_is_confirmed_by_keyboard(field, monkeypatch):
    monkeypatch.setattr(bridge, "value_of", lambda h, rid: {"available": True, "value": "abc" if rid == "A" else ""})
    r = rr._fill_target("900", {"target_ref": "page:0:1#5", "text": "abc", "revision": 5})
    assert r["success"] and r["outcome"]["state"] == ao.CONFIRMED_SUCCESS and r["outcome"]["path"] == "keyboard"
    assert field["typed"] == 3


def test_the_tool_reports_the_partial_entry_and_does_not_retry(field, monkeypatch):
    field["moved_after"] = 2
    calls = {"n": 0}
    real = rr._fill_target

    def once(h, p):
        calls["n"] += 1
        return real(h, p)

    monkeypatch.setattr(rr, "execute", lambda action, payload, timeout=0: once("900", payload))
    monkeypatch.setattr(bt.runtime_router, "execute", lambda action, payload, timeout=0: once("900", payload))
    r = registry.get("browser_type").handler({"target_ref": "page:0:1#5", "text": "abcdef", "revision": 5})
    assert not r.success and r.executed is True and calls["n"] == 1         # no automatic retry
    assert r.data["outcome"]["state"] == ao.UNCERTAIN and r.data["outcome"]["dispatched"] == "partial"
    assert field["typed"] == 2


# ---- the loop does not send an unconfirmed press again -----------------------------------
def test_a_press_that_only_changed_the_page_is_not_sent_again(monkeypatch):
    from app.agent import loop
    from app.agent.providers.base import ProviderResponse, ToolCall
    from app.agent.providers.scripted import ScriptedProvider

    press = ProviderResponse(tool_calls=[ToolCall("browser_click", {"target_ref": "page:0:1#4"}, "p")])
    provider = ScriptedProvider([press, press, ProviderResponse(text="按過了，我先看頁面。")])
    calls = []

    def fake_run_tool(name, arguments, **kwargs):
        calls.append(name)
        return ToolResult(success=True, summary="已按下，頁面有變化", executed=True, verified=False,
                          data={"outcome": ao.make(ao.STATE_CHANGED, dispatched=True, path="uia_invoke")})

    monkeypatch.setattr(loop.executor, "run_tool", fake_run_tool)
    res = loop.run_tool_loop(provider, "按產生月報", conversation_id="unconfirmed-press-dedup", max_steps=4)
    assert calls == ["browser_click"]                                      # never pressed twice
    skipped = [s for s in res["steps"] if "沒有再送一次" in s.get("summary", "")]
    assert skipped and not any(s.get("verified") for s in skipped)         # held, not called verified


def test_a_press_that_changed_nothing_may_be_asked_again(monkeypatch):
    # As before the repair: a press with no effect is not held (the model may decide to press).
    from app.agent import loop
    from app.agent.providers.base import ProviderResponse, ToolCall
    from app.agent.providers.scripted import ScriptedProvider

    press = ProviderResponse(tool_calls=[ToolCall("browser_click", {"target_ref": "page:0:1#4"}, "p")])
    provider = ScriptedProvider([press, press, ProviderResponse(text="好。")])
    calls = []

    def fake_run_tool(name, arguments, **kwargs):
        calls.append(name)
        return ToolResult(success=True, summary="沒有變化", executed=True, verified=False,
                          data={"outcome": ao.make(ao.INPUT_SENT_NO_CHANGE, dispatched=True)})

    monkeypatch.setattr(loop.executor, "run_tool", fake_run_tool)
    loop.run_tool_loop(provider, "按一下", conversation_id="no-change-press", max_steps=4)
    assert calls == ["browser_click", "browser_click"]
