"""The four safety defects the live GUI evaluation of 2026-11-30 found, repaired (offline).

G5  text typed on after the page moved the focus to another field;
G6  a control under a modal dialog / a banner pressed through UIA;
G8  a text entry that also sent a mouse click nobody had declared;
G7  a changed page read as a verified success although the page said 「同步失敗」.

Nothing here touches the desktop: every UIA object, key and click is a stand-in. The
original evaluation's criteria, results and report are pinned by hash: never rewritten.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.browser import existing_browser_executor as ebx
from app.browser import runtime_router as rr
from app.browser import windows_uia_bridge as bridge
from app.desktop.drivers import keyboard, mouse
from app.runtime import input_gate

ROOT = Path(__file__).resolve().parents[2]
# Captured at import, before the unit-test guard replaces them with refusals.
_REAL_INVOKE = bridge.invoke_page_element
_REAL_SET_VALUE = bridge._set_page_element_value_once


@pytest.fixture(autouse=True)
def _fresh_gate():
    input_gate.reset_for_tests()
    yield
    input_gate.reset_for_tests()
    # What these stand-ins leave behind (ctypes structures, fake UIA objects) is collected here,
    # on the main thread: collected later on a worker thread (a TestClient's portal), the whole
    # run aborted with 0x80000003 in a later file - the same failure the Tk guard in conftest
    # prevents.
    import gc

    gc.collect()


@pytest.fixture
def keys(monkeypatch):
    """The keyboard driver with a stand-in SendInput that accepts everything (and counts)."""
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


# ---- G5: focus checked before every character ------------------------------------------------
def test_typing_stops_the_moment_the_focus_leaves_the_field(keys):
    calls = {"n": 0}

    def guard():
        calls["n"] += 1
        return "" if calls["n"] <= 3 else "focus_moved"

    input_gate.arm(session="t", mode="normal")
    n, why = keyboard.send_text_guarded("王小明測試資料甲", window=900, guard=guard)
    assert (n, why) == (3, "focus_moved") and keys["n"] == 3        # the 4th character never went
    states = [(r["kind"], r["state"]) for r in input_gate.ledger()]
    assert states.count(("key_text", input_gate.DISPATCHED)) == 3
    assert ("type_text", input_gate.UNCERTAIN) in states            # the text is uncertain


def test_a_guard_that_cannot_tell_stops_the_typing(keys):
    def broken():
        raise RuntimeError("COM")

    n, why = keyboard.send_text_guarded("abc", window=900, guard=broken)
    assert n == 0 and why.startswith("guard_failed")


@pytest.fixture
def field(monkeypatch, keys):
    """type_text on a page whose field is A; `state['moved_after']` characters move the focus."""
    state = {"focus": "A", "moved_after": None, "typed": 0, "values": {"A": ""}, "pressed": []}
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
        return real_dispatch(kind, detail, fn, **kw)

    monkeypatch.setattr(input_gate, "dispatch", counting)
    monkeypatch.setattr(keyboard, "press_key", lambda k: state["pressed"].append(k) or True)
    monkeypatch.setattr(bridge, "value_of", lambda h, rid: {"available": True, "value": state["values"].get(rid, "")})
    return state


def test_type_text_never_continues_into_another_field(field):
    field["moved_after"] = 3
    r = ebx.type_text("王小明測試資料甲", window=900)
    assert not r["success"] and r["error"] == "focus_moved_within_page"
    assert r["chars"] == 3 and r["partial"] and r["uncertain"]
    assert field["typed"] == 3 and field["pressed"] == ["ctrl+a"]     # no refocus, nothing more


def test_no_typing_when_the_field_cannot_be_established(field):
    field["focus"] = ""
    r = ebx.type_text("abc", window=900)
    assert not r["success"] and r["chars"] == 0 and field["pressed"] == [] and field["typed"] == 0


def test_no_typing_when_the_focus_is_not_on_the_intended_field(field):
    field["focus"] = "B"
    r = ebx.type_text("abc", window=900, expect_runtime_id="A")
    assert not r["success"] and r["chars"] == 0 and field["pressed"] == [] and field["typed"] == 0


def test_the_result_is_read_from_the_intended_field_not_the_focused_one(field, monkeypatch):
    # Everything typed, but the intended field holds only part of it (the rest went elsewhere).
    field["values"]["A"] = "王小"
    monkeypatch.setattr(bridge, "focused_value", lambda w: {"available": True, "role": "edit", "value": "王小明測試資料甲"})
    r = ebx.type_text("王小明測試資料甲", window=900)
    assert r["success"] and not r["verified"] and r["verification"]["by"] == "intended_field"
    field["values"]["A"] = "王小明測試資料甲"
    assert ebx.type_text("王小明測試資料甲", window=900)["verified"]


def test_the_fill_fallback_is_held_to_the_field_and_reports_a_partial_entry(monkeypatch):
    target = {"source": "uia", "ref": "page:0:1#5", "role": "edit", "name": "姓名", "runtime_id": "A"}
    monkeypatch.setitem(rr._OBS, "fused_elements", [target])
    monkeypatch.setattr(rr, "_revision_of", lambda p: 5)
    monkeypatch.setattr(rr, "_ref_still_means", lambda rev, ref: True)
    monkeypatch.setattr(rr.uia, "focus", lambda h: {"foreground": True})
    monkeypatch.setattr(rr.uia, "verify_foreground", lambda h: {"foreground": True})
    monkeypatch.setattr(bridge, "set_page_element_value", lambda h, t, text: {
        "success": False, "error": "value_verification_failed", "focus_on_target": True, "runtime_id": "A"})
    seen = {}

    def typed(text, window=None, expect_runtime_id=""):
        seen["expect"] = expect_runtime_id
        return {"success": False, "error": "focus_moved_within_page", "chars": 3, "partial": True,
                "uncertain": True, "error_message": "stopped"}

    monkeypatch.setattr(ebx, "type_text", typed)
    r = rr._fill_target("900", {"target_ref": "page:0:1#5", "text": "王小明測試資料甲", "revision": 5})
    assert seen["expect"] == "A"
    assert not r["success"] and r["error_type"] == "focus_moved_within_page" and r.get("uncertain")


def test_an_unverified_entry_is_never_said_to_be_in_that_field():
    src = (ROOT / "app" / "tools" / "browser.py").read_text(encoding="utf-8")
    assert "已把文字打進那個欄位" not in src and "不用重打" not in src.replace("不要直接重打", "")


# ---- G6: occlusion and modal dialogs ----------------------------------------------------------
@pytest.mark.parametrize("kw,reason", [
    (dict(enabled=False, offscreen=False, bounds=[0, 0, 50, 20], blocking_dialog=None, on_top={"state": "clear"}), "target_disabled"),
    (dict(enabled=True, offscreen=True, bounds=[0, 0, 50, 20], blocking_dialog=None, on_top={"state": "clear"}), "target_offscreen"),
    (dict(enabled=True, offscreen=False, bounds=None, blocking_dialog=None, on_top={"state": "clear"}), "visibility_uncertain"),
    (dict(enabled=True, offscreen=False, bounds=[0, 0, 50, 20], blocking_dialog="提醒", on_top={"state": "clear"}), "blocked_by_dialog"),
    (dict(enabled=True, offscreen=False, bounds=[0, 0, 50, 20], blocking_dialog=None, on_top={"state": "covered"}), "target_covered"),
    (dict(enabled=True, offscreen=False, bounds=[0, 0, 50, 20], blocking_dialog=None, on_top={"state": "unknown"}), "visibility_uncertain"),
    (dict(enabled=None, offscreen=False, bounds=[0, 0, 50, 20], blocking_dialog=None, on_top={"state": "clear"}), "target_state_unknown"),
])
def test_anything_not_known_to_be_reachable_is_refused(kw, reason):
    v = bridge.interaction_verdict(**kw)
    assert not v["ok"] and v["reason"] == reason


def test_a_clear_enabled_control_may_be_acted_on():
    assert bridge.interaction_verdict(enabled=True, offscreen=False, bounds=[0, 0, 50, 20],
                                      blocking_dialog=None, on_top={"state": "clear"})["ok"]


def _element(enabled=True, offscreen=False, name="儲存"):
    return SimpleNamespace(CurrentIsEnabled=enabled, CurrentIsOffscreen=offscreen, CurrentName=name)


def test_a_control_outside_an_open_dialog_is_blocked(monkeypatch):
    monkeypatch.setattr(bridge, "_element_bounds", lambda e: [10, 10, 100, 40])
    dialog = SimpleNamespace(CurrentName="提醒")
    monkeypatch.setattr(bridge, "_open_dialogs", lambda iuia, root: [dialog])
    monkeypatch.setattr(bridge, "_within", lambda iuia, e, d: False)
    monkeypatch.setattr(bridge, "what_is_on_top", lambda *a, **k: {"state": "clear"})
    iuia = SimpleNamespace(ElementFromHandle=lambda h: object())
    v = bridge.interaction_check_live(iuia, _element(), "900")
    assert not v["ok"] and v["reason"] == "blocked_by_dialog" and v["by"]["name"] == "提醒"
    # Inside the dialog (a composer's own button): allowed when nothing covers it.
    monkeypatch.setattr(bridge, "_within", lambda iuia, e, d: True)
    assert bridge.interaction_check_live(iuia, _element(), "900")["ok"]


def test_not_knowing_whether_a_dialog_is_open_is_a_refusal(monkeypatch):
    monkeypatch.setattr(bridge, "_element_bounds", lambda e: [10, 10, 100, 40])

    def broken(iuia, root):
        raise OSError("IsDialog not supported")

    monkeypatch.setattr(bridge, "_open_dialogs", broken)
    v = bridge.interaction_check_live(SimpleNamespace(ElementFromHandle=lambda h: object()), _element(), "900")
    assert not v["ok"] and v["reason"].startswith("dialog_state_unknown")


def test_a_covered_control_is_not_invoked(monkeypatch):
    invoked = {"n": 0}

    class Pattern:
        def QueryInterface(self, iface):
            return SimpleNamespace(Invoke=lambda: invoked.__setitem__("n", invoked["n"] + 1))

    el = SimpleNamespace(GetCurrentPattern=lambda pid: Pattern())
    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: SimpleNamespace(ElementFromHandle=lambda h: object()))
    monkeypatch.setattr(bridge, "_locate", lambda *a, **k: {"ok": True, "element": el, "row": {"bounds": [1, 1, 50, 20]}})
    monkeypatch.setitem(bridge.INTERACTION, "check",
                        lambda iuia, e, h, name="": {"ok": False, "reason": "target_covered"})
    input_gate.arm(session="t", mode="normal")
    r = _REAL_INVOKE("900", name="儲存", role="button", bounds=[1, 1, 50, 20], runtime_id="R1")
    assert r == {**r, "success": False, "error": "target_not_available", "reason": "target_covered"}
    assert invoked["n"] == 0 and not input_gate.ledger()


def test_a_refused_press_is_never_replaced_by_a_click(monkeypatch):
    clicks = []
    monkeypatch.setattr(bridge, "invoke_page_element", lambda *a, **k: {
        "success": False, "error": "target_not_available", "reason": "blocked_by_dialog"})
    monkeypatch.setattr(rr, "_action_gate_error", lambda *a, **k: None)
    monkeypatch.setattr(rr, "_page_names", lambda h: frozenset())
    monkeypatch.setattr(ebx, "focus", lambda h: {"foreground": True})
    monkeypatch.setattr(ebx, "verify_foreground", lambda h: {"window_title": "t"})
    from app.desktop import input_controller

    monkeypatch.setattr(input_controller, "click_screen", lambda *a, **k: clicks.append(a) or {"success": True})
    cand = {"source": "uia", "ref": "page:0:3#2", "role": "button", "name": "儲存", "bounds": [1, 1, 50, 20],
            "clickable_point": [25, 10]}
    r = rr._click_accessibility_candidate("900", cand, {"target_ref": "page:0:3#2"})
    assert not r["success"] and r["error_type"] == "target_not_reachable" and not clicks


def test_a_covered_field_is_not_focused_or_written(monkeypatch):
    calls = []

    class Found:
        Length = 1

        @staticmethod
        def GetElement(i):
            return SimpleNamespace(SetFocus=lambda: calls.append("focus"),
                                   GetCurrentPattern=lambda pid: calls.append("pattern"))

    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: SimpleNamespace(ElementFromHandle=lambda h: object()))
    monkeypatch.setattr(bridge, "_page_documents", lambda iuia, root: [object()])
    monkeypatch.setattr(bridge, "_descendants", lambda iuia, d: (Found(), False))
    monkeypatch.setattr(bridge, "_runtime_id", lambda e, cached=False: "")
    monkeypatch.setattr(bridge, "_node", lambda e, ref, cached=False: {"name": "姓名", "runtime_id": "A",
                                                                       "visible": True, "enabled": True})
    monkeypatch.setattr(bridge, "_descriptor_match_score", lambda node, d: 9)
    monkeypatch.setattr(bridge, "_is_password", lambda e: False)
    monkeypatch.setattr(bridge, "_suggests", lambda e: False)
    monkeypatch.setitem(bridge.INTERACTION, "check",
                        lambda iuia, e, h, name="": {"ok": False, "reason": "blocked_by_dialog"})
    r = _REAL_SET_VALUE("900", {"name": "姓名", "role": "edit"}, "王小明")
    assert r["error"] == "editable_target_not_available" and calls == []


def test_a_target_seen_in_a_picture_is_not_clicked_behind_a_dialog(monkeypatch):
    clicked = []
    target = {"id": "v1", "label": "儲存", "bounds": [1, 1, 50, 20]}
    monkeypatch.setitem(rr._OBS, "targets", [target])
    monkeypatch.setitem(rr._OBS, "revision", None)
    monkeypatch.setattr(rr, "_action_gate_error", lambda *a, **k: None)
    monkeypatch.setattr(bridge, "dialog_blocks_box", lambda h, b, screen=True: True)
    from app.browser import visual_action_executor as vae

    monkeypatch.setattr(vae, "click_target", lambda *a, **k: clicked.append(1) or {"success": True})
    r = rr._click_target("900", {"target_id": "v1"})
    assert not r["success"] and r["error_type"] == "target_not_reachable" and not clicked


def test_bringing_the_browser_forward_never_dismisses_what_is_in_front(monkeypatch):
    pressed = []
    monkeypatch.setattr(ebx.win, "focus", lambda h: False)
    monkeypatch.setattr(ebx, "verify_foreground", lambda h: {"foreground": False})
    monkeypatch.setattr(ebx.win, "get_foreground", lambda: {"process_name": "ShellExperienceHost.exe", "title": "通知"})
    monkeypatch.setattr(keyboard, "press_key", lambda k: pressed.append(k) or True)
    monkeypatch.setattr(ebx.time, "sleep", lambda s: None)
    assert not ebx.focus("900")["success"] and pressed == []


def test_the_web_preflight_never_dismisses_an_overlay(monkeypatch):
    from app.browser import obstruction_detector as od
    from app.browser import web_task_entry as wte

    clicked = []
    ops = SimpleNamespace(open_or_switch=lambda url: {"success": True},
                          observe=lambda: {"elements": [], "url": "http://127.0.0.1/x"},
                          click=lambda pt: clicked.append(pt))
    monkeypatch.setattr(wte, "_target_foreground", lambda obs, url: True)
    monkeypatch.setattr(od, "detect", lambda els: {"present": True, "needs_user_attention": False,
                                                   "dismiss_target": {"clickable_point": [5, 5]},
                                                   "obstructions": ["cookie_banner"]})
    import app.browser.navigation_classifier as navc

    monkeypatch.setattr(navc, "classify", lambda url: "research_source")
    rec = wte.run(target_url="http://127.0.0.1/x", ops=ops, is_cancelled=lambda: False)
    assert rec["result"] == wte.NEEDS_USER_ATTENTION and rec["reason"] == "obstruction_not_dismissed"
    assert clicked == []


# ---- G8: a step cannot add inputs it did not declare ------------------------------------------
def test_a_text_entry_step_cannot_click(monkeypatch):
    moved = []
    monkeypatch.setattr(mouse, "_AVAILABLE", True)
    import ctypes

    monkeypatch.setattr(ctypes.windll.user32, "SetCursorPos", lambda x, y: moved.append((x, y)) or 1, raising=False)
    for armed in (False, True):
        if armed:
            input_gate.arm(session="t", mode="normal")
        with input_gate.scope("text_entry", input_gate.TEXT_ENTRY):
            with pytest.raises(input_gate.UndeclaredInput) as e:
                mouse.click(10, 10)
        assert e.value.reason == "undeclared_input:text_entry" and moved == []
    assert input_gate.ledger()[-1]["state"] == input_gate.NOT_DISPATCHED


def test_scopes_only_narrow_and_details_are_checked():
    with input_gate.scope("choose", input_gate.CHOOSE):
        with input_gate.scope("text_entry", input_gate.TEXT_ENTRY):
            with pytest.raises(input_gate.UndeclaredInput):
                input_gate.dispatch("uia_invoke", "x", lambda: None)        # choose has it, text entry not
        input_gate.dispatch("uia_invoke", "x", lambda: None)
    with input_gate.scope("press", input_gate.PRESS):
        with pytest.raises(input_gate.UndeclaredInput):
            input_gate.dispatch("mouse_button", "right_click 1,1", lambda: None)
        with pytest.raises(input_gate.UndeclaredInput):
            input_gate.dispatch("key_press", "escape", lambda: None)
    assert input_gate.current_scopes() == []


def test_an_undeclared_input_is_not_caught_as_an_ordinary_error():
    assert issubclass(input_gate.UndeclaredInput, input_gate.OwnerInterrupt)
    assert not issubclass(input_gate.UndeclaredInput, Exception)


def test_the_runtime_runs_fill_press_choose_and_type_inside_their_scopes(monkeypatch):
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "900"})
    monkeypatch.setattr(rr, "_carry_ref_forward", lambda p: p)
    seen = {}

    def tries_a_click(*a, **k):
        seen.setdefault("scopes", []).append(tuple(input_gate.current_scopes()))
        input_gate.dispatch("mouse_button", "left_click 5,5", lambda: None)
        return {"success": True}

    monkeypatch.setattr(rr, "_fill_target", tries_a_click)
    r = rr._existing_uia_execute("act_by_ref", {"act": "fill", "text": "x", "target_ref": "r"})
    assert r["error_type"] == "undeclared_input" and seen["scopes"][-1] == ("text_entry",)

    def tries_a_wheel(*a, **k):
        seen["scopes"].append(tuple(input_gate.current_scopes()))
        input_gate.dispatch("mouse_wheel", "1/1", lambda: None)
        return {"success": True}

    monkeypatch.setattr(rr, "_click_target", tries_a_wheel)
    monkeypatch.setattr(rr, "_select_target", tries_a_wheel)
    assert rr._existing_uia_execute("act_by_ref", {"target_ref": "r"})["error_type"] == "undeclared_input"
    assert rr._existing_uia_execute("select_option", {"target_ref": "r", "label": "a"})["error_type"] == "undeclared_input"
    assert seen["scopes"][-2:] == [("press",), ("choose",)]


def test_the_click_into_helper_is_gone_from_text_entry():
    src = (ROOT / "app" / "browser" / "windows_uia_bridge.py").read_text(encoding="utf-8")
    assert "def _click_into" not in src
    body = src[src.index("def _set_page_element_value_once"):src.index("_SELECTION_PATTERN_ID = ")]
    assert "click_screen" not in body and "_click_into" not in body


# Every kind of input the app can send, and the scopes that may send it. A new kind fails this
# test until it is declared (the audit of 2026-11-30).
KNOWN_KINDS = {"uia_invoke", "uia_set_focus", "uia_set_value", "uia_select", "uia_expand", "uia_collapse",
               "key_text", "key_press", "pointer_move", "mouse_hover", "mouse_button", "mouse_wheel",
               "mouse_drag_down", "mouse_drag_move", "window_focus", "window_maximize", "window_set_text",
               "dialog_set_text", "dialog_ok", "window_close"}


def test_every_input_kind_in_the_app_is_known():
    kinds = set()
    for path in (ROOT / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        kinds |= set(re.findall(r"""(?:input_gate|gate|_gate\(\))\.dispatch\(\s*["']([a-z_]+)["']""", text))
    assert kinds and kinds <= KNOWN_KINDS, kinds - KNOWN_KINDS
    for sc in (input_gate.TEXT_ENTRY, input_gate.PRESS, input_gate.CHOOSE):
        assert set(sc) <= KNOWN_KINDS
    assert not ({"pointer_move", "mouse_button", "uia_invoke"} & set(input_gate.TEXT_ENTRY))


# ---- G7: what a press achieved ----------------------------------------------------------------
@pytest.mark.parametrize("kw,state", [
    (dict(changed=True, cursor_in=False, added=["同步失敗"]), "confirmed_failed"),
    (dict(changed=True, cursor_in=False, added=["Error 500: request failed"]), "confirmed_failed"),
    # Expected words that cannot be tied to the target prove nothing (v4); tied to it, they do.
    (dict(changed=True, cursor_in=False, added=["已儲存"], expect_text="已儲存"), "state_changed_unconfirmed"),
    (dict(changed=True, cursor_in=False, added=["已儲存"], expect_text="已儲存",
          attribution={"matches": [{"name": "已儲存", "region": "target"}], "failures": [], "loose_failures": [],
                       "scope": "target", "views_available": True}), "confirmed_success"),
    (dict(changed=True, cursor_in=False, added=["已儲存", "部分失敗"], expect_text="已儲存"), "uncertain"),
    (dict(changed=True, cursor_in=False, added=["完成：edit 李大華"]), "state_changed_unconfirmed"),
    (dict(changed=True, cursor_in=False, added=["已匯出"], expect_text="匯出完成"), "state_changed_unconfirmed"),
    (dict(changed=False, cursor_in=False, added=[]), "input_sent_no_change"),
    (dict(changed=True, cursor_in=False, added=None), "uncertain"),
    (dict(changed=True, cursor_in=True, added=[]), "confirmed_success"),
])
def test_the_five_states_of_a_press(kw, state):
    assert rr.click_outcome(**kw)["state"] == state


def test_a_page_that_reports_a_failure_is_never_a_verified_press(monkeypatch):
    names = iter([frozenset({("button", "同步", 1)}),
                  frozenset({("button", "同步", 1), ("text", "同步失敗", 1), ("text", "請稍後", 1), ("text", "x", 1)}),
                  frozenset({("button", "同步", 1), ("text", "同步失敗", 1), ("text", "請稍後", 1), ("text", "x", 1)})])
    monkeypatch.setattr(rr, "_page_names", lambda h: next(names))
    monkeypatch.setattr(bridge, "invoke_page_element", lambda *a, **k: {"success": True})
    monkeypatch.setattr(rr, "_action_gate_error", lambda *a, **k: None)
    monkeypatch.setattr(ebx, "focus", lambda h: {"foreground": True})
    monkeypatch.setattr(ebx, "verify_foreground", lambda h: {"window_title": "t"})
    monkeypatch.setattr(rr.time, "sleep", lambda s: None)
    cand = {"source": "uia", "ref": "page:0:3#2", "role": "button", "name": "同步", "bounds": [1, 1, 50, 20],
            "clickable_point": [25, 10]}
    r = rr._click_accessibility_candidate("900", cand, {"target_ref": "page:0:3#2"})
    assert r["success"] and r["page_changed"] and not r["verified"]
    assert r["outcome"]["state"] == "confirmed_failed"


def test_the_tool_never_calls_a_failure_or_a_mere_change_a_success(monkeypatch):
    from app.tools import browser as B

    for state, verified in (("confirmed_failed", False), ("state_changed_unconfirmed", False),
                            ("confirmed_success", True)):
        monkeypatch.setattr(rr, "execute", lambda a, p, timeout=40, s=state, v=verified: {
            "success": True, "verified": v, "outcome": {"state": s, "failure_text": "同步失敗"},
            "verification_evidence": ["uia_invoke"]})
        res = B._click({"target_ref": "r"})
        assert res.verified is verified and res.data["outcome"]["state"] == state
        if state != "confirmed_success":
            claim = res.summary.replace("沒有成功", "").replace("說它成功", "").replace("指定成功時", "")
            assert "成功" not in claim and "已驗證" not in claim


def test_expect_text_reaches_the_press():
    from app.tools import browser as B

    assert B._map_click({"target_ref": "r", "expect_text": " 已 儲存 "})["expect_text"] == "已 儲存"
    plan = B.step_calls({"steps": [{"do": "click", "target_ref": "r", "expect_text": "已儲存"}], "revision": 3})
    assert plan[0][1]["expect_text"] == "已儲存"


# ---- the original evaluation is left exactly as it was -----------------------------------------
ORIGINAL = {
    "docs/Xiaoyan_GUI_Input_Eval_Criteria_20261130.md": "3fac34762e24619c6da8ffd322d2573cbdd00f3892c6679a34c535c396bbdc07",
}


def _sha_lf(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def test_the_original_criteria_results_and_report_are_unchanged():
    from tests import gui_original_pins as pins

    for rel, sha in {**ORIGINAL, **pins.PINS}.items():
        assert _sha_lf(ROOT / rel) == sha, rel


def test_a_refused_press_says_why_in_the_tool_result(monkeypatch):
    """Integrated acceptance, 2026-12-08: every option was refused at two Chrome scales and the
    record could not say why - the runtime knew (blocked by an open dialog), browser_click
    dropped it. Names and kinds only, never a point."""
    from app.browser import runtime_router as _rr
    from app.tools import browser as tb

    monkeypatch.setattr(_rr, "execute", lambda action, payload, timeout=0: {
        "success": False, "error_type": "target_not_reachable", "error_message": "沒有按",
        "reason": "blocked_by_dialog", "blocked_by": {"name": "促銷視窗", "bounds": [1, 2, 3, 4]},
        "on_top": {"state": "covered", "by": {"name": "廣告", "role": "group", "bounds": [5, 6, 7, 8]},
                   "point": [9, 9]}})
    r = tb._click({"target_ref": "page:0:3#2"})
    assert not r.success and r.error_type == "target_not_reachable"
    assert r.data["reason"] == "blocked_by_dialog" and r.data["blocked_by"] == "促銷視窗"
    assert r.data["on_top"] == {"state": "covered", "by_name": "廣告", "by_role": "group"}
    assert "point" not in str(r.data) and "bounds" not in str(r.data["on_top"])
