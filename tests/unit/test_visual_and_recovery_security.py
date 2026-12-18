"""The P0f protections, held on the CURRENT code for what was added after P0f (2026-12-03):
desktop_look / desktop_click_visual, the circle tracker (app.agent.recovery), and Save As.
Offline: Windows is the P0f tests' own stand-in; nothing is captured, clicked or typed."""

from __future__ import annotations

import time

import pytest

from app.agent import executor, loop, progress, recovery, safety, turn_context
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.desktop import worker
from app.tools import results
from tests.unit.test_p0f_browser_owned_dialog import Machine

OVERWRITE_SCREEN = "確認另存新檔\n會議紀錄_原始.txt 已經存在。\n您要取代它嗎？\n是(Y)\n否(N)"


@pytest.fixture
def machine(monkeypatch):
    return Machine(monkeypatch)


@pytest.fixture
def look(monkeypatch):
    """The worker's latest look, put back afterwards."""
    for k, v in {"revision": 0, "handle": "", "rect": None, "pid": 0, "targets": {}, "at": 0.0,
                 "context": ""}.items():
        monkeypatch.setitem(worker._LOOK, k, v)

    def set_look(handle: str, context: str = "", targets=None):
        worker._LOOK.update(revision=worker._LOOK["revision"] + 1, handle=handle, at=time.time(),
                            context=context, targets=dict(targets or {}))
        return worker._LOOK["revision"]

    return set_look


# ---- 1-3. a browser's window or dialog, or one of unknown ownership: never looked at or clicked
@pytest.mark.parametrize("handle,why", [
    ("500", "browser_through_browser_tools"),     # Chrome's own window
    ("777", "browser_through_browser_tools"),     # a file dialog owned by Chrome, shown by PickerHost
    ("778", "browser_through_browser_tools"),     # a dialog shown by a Chrome child process
    ("999", "window_owner_unknown"),              # a window whose process cannot be read
])
def test_the_real_owner_chain_guard_refuses_looks_and_visual_clicks(machine, look, handle, why):
    refused = worker._guard_refusal("look_window", {"window_handle": handle})
    assert refused is not None and refused.get("error_type") == why
    look(handle)
    refused = worker._guard_refusal("click_visual", {"target_id": "v1", "look_revision": worker._LOOK["revision"]})
    assert refused is not None and refused.get("error_type") == why


@pytest.mark.parametrize("handle", ["700", "710"])
def test_a_program_and_its_own_dialog_may_be_looked_at(machine, look, handle):
    assert worker._guard_refusal("look_window", {"window_handle": handle}) is None
    look(handle)
    assert worker._guard_refusal("click_visual", {"target_id": "v1", "look_revision": 1}) is None


def test_an_owner_that_cannot_be_read_fails_closed(machine, look):
    from tests.unit.test_p0f_browser_owned_dialog import UNREADABLE

    machine.owners["710"] = UNREADABLE
    refused = worker._guard_refusal("look_window", {"window_handle": "710"})
    assert refused is not None and refused.get("error_type") == "window_owner_unknown"


def test_typing_after_a_visual_look_still_goes_through_the_browser_rule(machine, monkeypatch):
    monkeypatch.setattr(worker, "working_window", lambda: {"handle": "500"})
    refused = worker._guard_refusal("type_text", {"text": "x"})
    assert refused is not None and refused.get("error_type") in ("use_browser_tools", "browser_through_browser_tools")


# ---- 6. an answer that would overwrite a file asks the owner, on any desktop path ----------------
def test_yes_on_a_replace_question_asks_and_no_does_not(look):
    rev = look("710", OVERWRITE_SCREEN, {"v1": {"label": "是(Y)", "role": "button", "point": [1, 1]},
                                         "v2": {"label": "否(N)", "role": "button", "point": [2, 2]}})
    yes = safety.evaluate("desktop_click_visual", {"target_id": "v1", "look_revision": rev})
    assert yes["requires_confirmation"] and yes["reason"] == "overwrite_existing_file" and yes["risk"] == "high"
    no = safety.evaluate("desktop_click_visual", {"target_id": "v2", "look_revision": rev})
    assert not no.get("requires_confirmation")


@pytest.mark.parametrize("key,asks", [("alt+y", True), ("y", True), ("Enter", True), ("escape", False), ("n", False)])
def test_a_yes_key_on_a_replace_question_asks(look, monkeypatch, key, asks):
    look("710", OVERWRITE_SCREEN)
    monkeypatch.setattr(worker, "working_window", lambda: {"handle": "710"})
    v = safety.evaluate("desktop_press_key", {"key": key})
    assert bool(v.get("requires_confirmation") and v.get("reason") == "overwrite_existing_file") is asks


def test_yes_on_a_question_that_is_not_about_a_file_is_not_called_an_overwrite(look):
    rev = look("700", "設定\n要套用這些變更嗎？\n是(Y)\n否(N)", {"v1": {"label": "是(Y)", "point": [1, 1]}})
    v = safety.evaluate("desktop_click_visual", {"target_id": "v1", "look_revision": rev})
    assert v.get("reason") != "overwrite_existing_file"


def test_a_ui_automation_click_on_yes_in_the_confirm_save_as_window_asks(monkeypatch):
    monkeypatch.setattr(worker._REGISTRY, "_window_handle", "710")
    monkeypatch.setattr(worker._REGISTRY, "_by_ref", {"d1": {"name": "是(Y)", "ref": "d1"}})
    monkeypatch.setattr(worker.win, "window_info", lambda h: {"title": "確認另存新檔"})
    from app.tools import desktop as desktop_tools

    monkeypatch.setattr(desktop_tools, "target_label", lambda a: "是(Y)")
    v = safety.evaluate("desktop_click", {"target_ref": "d1"})
    assert v["requires_confirmation"] and v["reason"] == "overwrite_existing_file"


def test_the_next_runs_original_is_read_only():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[2] / "scripts" / "autonomous_visual_notepad_live.py").read_text(
        encoding="utf-8")
    assert "os.chmod(fixture, 0o444)" in source and "os.access(fixture, os.W_OK)" in source


# ---- 7-8. the circle tracker: never lets through what a rule refused, and backing out is bounded
SCREEN = {"window_title": "另存新檔", "visible_text": ["檔案名稱(N): 修改.txt", "存檔(S)", "取消"]}


def test_backing_out_is_never_refused_but_not_without_end():
    t = recovery.Tracker()
    for _ in range(recovery.RETREAT_REPEATS + 1):
        t.observed("desktop_look", SCREEN)
        verdict = t.before("desktop_press_key", {"key": "escape"})
        if verdict is None:
            t.acted("desktop_press_key", {"key": "escape"})
    assert verdict is None                                            # the first time and the bound: allowed
    t.observed("desktop_look", SCREEN)
    stop = t.before("desktop_press_key", {"key": "escape"})
    assert stop is not None and stop["stop"]


def test_moving_around_a_list_is_allowed_within_a_bound():
    t = recovery.Tracker()
    lst = {"window_title": "檔案總管", "visible_text": ["a.txt", "b.txt", "c.txt"]}
    for _ in range(recovery.NAV_REPEATS + 1):            # the first press, then NAV_REPEATS repeats
        t.observed("desktop_look", lst)
        assert t.before("desktop_press_key", {"key": "down"}) is None
        t.acted("desktop_press_key", {"key": "down"})
    t.observed("desktop_look", lst)
    assert t.before("desktop_press_key", {"key": "down"})["stop"]


def test_the_same_words_on_a_clearly_different_picture_are_a_different_screen():
    t = recovery.Tracker()
    t.observed("desktop_look", {**SCREEN, "picture_dhash": "0000000000000000"})
    t.acted("desktop_click_visual", {"target_id": "v1"}, label="存檔(S)")
    assert t.observed("desktop_look", {**SCREEN, "picture_dhash": "ffffffffffff0000"}) == ""   # changed
    assert t.before("desktop_click_visual", {"target_id": "v1"}, label="存檔(S)") is None
    t.acted("desktop_click_visual", {"target_id": "v1"}, label="存檔(S)")
    assert "和之前看過的一樣" in t.observed("desktop_look", {**SCREEN, "picture_dhash": "ffffffffffff0001"})
    assert t.before("desktop_click_visual", {"target_id": "v1"}, label="存檔(S)") is not None


def test_a_dangerous_label_is_not_treated_as_backing_out():
    assert not recovery.is_retreat("desktop_click_visual", {}, "不要儲存(N)")
    assert not recovery.is_retreat("desktop_click_visual", {}, "是(Y)")
    assert recovery.is_retreat("desktop_click_visual", {}, "否(N)") and recovery.is_retreat("desktop_click_visual", {}, "取消")


def test_a_refused_action_is_never_let_through_and_never_counted_as_done(monkeypatch):
    """Safety refuses a call twice; the tracker neither marks it done nor makes it pass."""
    from app.tools import contracts, manifest, registry

    registry.ensure_loaded()
    for name in ("desktop_look", "desktop_click_visual"):
        monkeypatch.setattr(registry._REGISTRY[name], "state", contracts.STABLE)
        monkeypatch.setattr(registry._REGISTRY[name], "has_integration_test", True)
    real = manifest.has_passing_test
    monkeypatch.setattr(manifest, "has_passing_test",
                        lambda n, v=None: n in ("desktop_look", "desktop_click_visual") or real(n, v))
    ran = []

    def run_tool(name, args, **kw):
        ran.append(name)
        if name == "desktop_look":
            return results.ok("看過畫面", dict(SCREEN), executed=True, verified=True)
        return results.fail("blocked_by_safety", "這個動作不允許。")            # executed=False

    monkeypatch.setattr(executor, "run_tool", run_tool)
    script = [ProviderResponse(tool_calls=[ToolCall("desktop_look", {"question": "q"}, "l1")]),
              ProviderResponse(tool_calls=[ToolCall("desktop_click_visual", {"target_id": "v1", "look_revision": 1}, "c1")]),
              ProviderResponse(tool_calls=[ToolCall("desktop_click_visual", {"target_id": "v1", "look_revision": 1}, "c2")]),
              ProviderResponse(text="這個動作被擋下了，我沒有做。")]
    turn_context.set_owner_text("按存檔")
    try:
        res = loop.run_tool_loop(ScriptedProvider(script), "按存檔", conversation_id="sec-1")
    finally:
        turn_context.set_owner_text("")
    clicks = [s for s in res.get("steps") or [] if s.get("tool") == "desktop_click_visual"]
    assert len(clicks) == 2 and all(s.get("error_type") == "blocked_by_safety" for s in clicks)
    assert not any(s.get("error_type") == "same_action_on_the_same_screen" for s in res.get("steps") or [])
    assert res["status"] != progress.DONE
