"""Facebook's category type-ahead (2026-12-07): the keyboard way first, the real mouse click as
the fallback - both judged by what the page then shows chosen. No browser, no window, no
model: every Windows call is a stand-in."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.browser import windows_uia_bridge as bridge

ROOT = Path(__file__).resolve().parents[2]


# ---- the checks a real click needs (after Playwright's actionability checks) ----
def test_a_click_needs_the_exact_option_on_screen_enabled_and_still():
    ok = dict(name="軟體", label="軟體", offscreen=False, enabled=True, box=[10, 10, 90, 30], box_again=[10, 10, 90, 30])
    assert bridge.click_option_problem(**ok) == ""
    assert bridge.click_option_problem(**{**ok, "name": " 軟 體 "}) == ""           # spacing is not a name
    assert bridge.click_option_problem(**{**ok, "name": "軟體公司"}) == "option_name_not_exact"
    assert bridge.click_option_problem(**{**ok, "offscreen": True}) == "option_offscreen"
    assert bridge.click_option_problem(**{**ok, "enabled": False}) == "option_disabled"
    assert bridge.click_option_problem(**{**ok, "box": None}) == "option_has_no_box"
    assert bridge.click_option_problem(**{**ok, "box_again": [10, 40, 90, 60]}) == "option_moving"
    assert bridge.click_option_problem(**{**ok, "box_again": None}) == "option_moving"
    assert bridge.click_option_problem(**{**ok, "label": ""}) == ""                # a boxless press names none


class _Opt:
    def __init__(self, name="軟體", boxes=None, offscreen=False, enabled=True):
        self.CurrentName, self.CurrentIsOffscreen, self.CurrentIsEnabled = name, offscreen, enabled
        self.boxes = list(boxes or [[10, 10, 90, 30]])


@pytest.fixture
def clicking(monkeypatch):
    seen = {"clicks": [], "top": {"state": "clear", "point": [50, 20]}, "click_ok": True, "hit_names": []}
    monkeypatch.setattr("time.sleep", lambda s: None)

    def box(iuia, option):
        b = option.boxes.pop(0) if len(option.boxes) > 1 else option.boxes[0]
        return b, True

    monkeypatch.setattr(bridge, "_option_box", box)

    def top(handle, bounds, name="", **identity):
        seen["hit_names"].append(name)
        return seen["top"]

    monkeypatch.setattr(bridge, "what_is_on_top", top)
    from app.desktop import input_controller

    def click(x, y, *, expect_window=None):
        seen["clicks"].append((x, y, expect_window))
        return {"success": seen["click_ok"], **({} if seen["click_ok"] else {"reason": "point_covered_by_other_window"})}

    monkeypatch.setattr(input_controller, "click_screen", click)
    return seen


def test_the_real_click_goes_where_the_option_was_seen_on_top_in_this_window(clicking):
    why: list = []
    assert bridge._click_option(object(), _Opt(), "500", label="軟體", why=why) is True
    assert clicking["clicks"] == [(50, 20, 500)] and why == ["clicked"] and clicking["hit_names"] == ["軟體"]


@pytest.mark.parametrize("option,top,expected", [
    (_Opt(name="軟體公司"), None, "option_name_not_exact"),
    (_Opt(offscreen=True), None, "option_offscreen"),
    (_Opt(boxes=[[10, 10, 90, 30], [10, 60, 90, 80]]), None, "option_moving"),
    (_Opt(), {"state": "covered", "by": {"role": "button", "name": "建立粉絲專頁"}}, "option_covered:button"),
    (_Opt(), {"state": "unknown", "reason": "other_window_on_top"}, "option_unknown:other_window_on_top"),
    (_Opt(boxes=[[10, 10, 90, 30], [10, 10, 90, 30], [10, 50, 90, 70]]), None, "option_moved_before_click"),
])
def test_no_click_unless_every_check_holds(clicking, option, top, expected):
    if top:
        clicking["top"] = top
    why: list = []
    assert bridge._click_option(object(), option, "500", label="軟體", why=why) is False
    assert clicking["clicks"] == [] and why == [expected]


def test_a_click_the_window_check_refuses_is_said(clicking):
    clicking["click_ok"] = False
    why: list = []
    assert bridge._click_option(object(), _Opt(), "500", label="軟體", why=why) is False
    assert why == ["click_point_covered_by_other_window"]


# ---- each way the list choice tried is said back ----
class _Pressable:
    def __init__(self, state):
        self.state, self.CurrentName = state, "軟體"

    def GetCurrentPattern(self, pid):
        state = self.state

        class _Inv:
            def QueryInterface(self, _):
                class _Do:
                    def Invoke(self):
                        state["pressed"] += 1
                return _Do()
        return _Inv() if pid == bridge._INVOKE_PATTERN_ID else None


@pytest.fixture
def choosing(monkeypatch):
    state = {"pressed": 0, "chosen": False, "click_why": "clicked"}
    option = _Pressable(state)
    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: object())
    monkeypatch.setattr(bridge, "_live_chooser", lambda iuia, h, d: object())
    monkeypatch.setattr(bridge, "interaction_check", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(bridge, "_options_under", lambda iuia, c, label: [option])
    monkeypatch.setattr(bridge, "_options_in_page", lambda iuia, h, label: [option])
    monkeypatch.setattr(bridge, "_runtime_id", lambda o: "r1")
    monkeypatch.setattr(bridge, "_open_chooser", lambda c, h: False)
    monkeypatch.setattr(bridge, "_field_holds", lambda c, label: True)          # the typed search words
    monkeypatch.setattr(bridge, "_list_shows", lambda iuia, h, d, label: False)
    monkeypatch.setattr(bridge, "_names_mentioning",
                        lambda iuia, h, label: {"移除 " + label} if state["chosen"] else set())
    monkeypatch.setattr("app.runtime.input_gate.dispatch", lambda kind, detail, fn, **k: fn())

    def click(iuia, o, h, *, label="", why=None):
        why.append(state["click_why"])
        if state["click_why"] == "clicked":
            state["chosen"] = True
            return True
        return False

    monkeypatch.setattr(bridge, "_click_option", click)
    monkeypatch.setattr("time.sleep", lambda s: None)
    return state


def test_the_press_that_does_nothing_then_the_real_click_that_chooses_are_both_said(choosing):
    r = bridge._select_in_page_list_once("500", {"ref": "page:0:47"}, "軟體")
    assert r["verified"] is True and r["how"] == "mouse"
    assert r["tries"] == ["press:invoke", "press:not_shown", "click:shown"]


def test_a_refused_click_is_said_with_its_reason(choosing):
    choosing["click_why"] = "option_covered:button"
    r = bridge._select_in_page_list_once("500", {"ref": "page:0:47"}, "軟體")
    assert r["verified"] is False and r["how"] == "invoke"
    assert r["tries"] == ["press:invoke", "press:not_shown", "click:option_covered:button", "open:not_opened"]


# ---- the category check: the keyboard way, then the click way, in the same run ----
def _runner():
    spec = importlib.util.spec_from_file_location("fb_live_two_ways", ROOT / "scripts" / "facebook_pages_list_live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


h = _runner()
FORM = "https://www.facebook.com/pages/creation/"


class _Res:
    def __init__(self, success=True, data=None, verified=False):
        self.success, self.data, self.verified = success, data or {}, verified
        self.error_type, self.verification_evidence = "", []


@pytest.fixture
def probe(monkeypatch):
    page = {"chip": False, "enter_chooses": False, "click_chooses": True, "enter_safe": True, "address": FORM}
    calls: list = []
    rr = type("RR", (), {"_OBS": {"revision": 1, "fused_elements": []}})()

    def draw():
        els = [{"source": "uia", "ref": "page:0:47", "role": "combobox", "name": "搜尋類別", "value": "軟體",
                "suggests": True}]
        if page["chip"]:
            els.append({"source": "uia", "ref": "page:0:60", "role": "button", "name": "移除 軟體"})
        rr._OBS["fused_elements"] = els

    class Ex:
        def run_tool(self, tool, args, confirmed=False):
            calls.append((tool, dict(args)))
            if tool == "social_accounts":
                return _Res(data={"account": {"status": "ok"}})
            if tool in ("browser_snapshot", "browser_navigate", "browser_wait", "browser_type"):
                draw()
                return _Res()
            if tool == "browser_press_key":
                if args.get("key") == "Enter" and page["enter_chooses"]:
                    page["chip"] = True
                if args.get("key") == "Enter" and page.get("leave_on_enter"):
                    page["address"] = "https://www.facebook.com/somewhere"
                return _Res()
            if tool == "browser_select_option":
                if page["click_chooses"]:
                    page["chip"] = True
                return _Res(success=page["click_chooses"], verified=page["click_chooses"],
                            data={"how": "mouse", "tries": "press:invoke>press:not_shown>click:shown"})
            raise AssertionError(tool)

    class WW:
        def of(self, conv):
            return {"handle": 500}

        def problem_now(self, conv, handle):
            return ""

        def _address(self, handle):
            return page["address"]

    class TC:
        def set_owner_text(self, t):
            pass

    import contextlib

    class Cancel:
        @staticmethod
        def task_scope(conv):
            return contextlib.nullcontext()

    state = {"read": True, "field": {"name": "搜尋類別", "role": "combobox", "value": "軟體"},
             "options": [{"name": "軟體", "selected": True, "keyboard_focus": False}],
             "focused": {"role": "combobox", "name": "搜尋類別", "in_window": True}}
    monkeypatch.setattr(h, "read_category_state", lambda handle, cats, **k: state)
    monkeypatch.setattr(h, "enter_is_safe", lambda s, cats: "" if page["enter_safe"] else "highlighted_options:0")
    monkeypatch.setattr(h.time, "sleep", lambda s: None)

    def go():
        return h.probe_category(Ex(), TC(), Cancel(), rr, WW(), cats=["軟體"], steps=[], stopped=lambda: False)

    return page, calls, go


def _tools(calls):
    return [t for t, a in calls if t not in ("browser_snapshot", "browser_wait")]


def test_the_keyboard_way_that_chooses_needs_no_click(probe):
    page, calls, go = probe
    page["enter_chooses"] = True
    out = go()
    assert out["chosen_by"] == "enter" and out["chosen_after_enter"] == ["軟體"] and "select" not in out
    assert "browser_select_option" not in _tools(calls)


def test_an_enter_that_chose_nothing_is_followed_by_the_click_way_in_the_same_run(probe):
    page, calls, go = probe
    out = go()
    assert out["chosen_after_enter"] == [] and out["chosen_by"] == "enter>select_option:ok"
    assert out["select"]["how"] == "mouse" and "click:shown" in out["select"]["tries"]
    assert _tools(calls)[-2:] == ["browser_press_key", "browser_select_option"]
    assert [a["key"] for t, a in calls if t == "browser_press_key"] == ["Down", "Enter"]


def test_no_enter_when_it_is_not_proven_safe_only_the_click_way(probe):
    page, calls, go = probe
    page["enter_safe"] = False
    out = go()
    assert [a["key"] for t, a in calls if t == "browser_press_key"] == ["Down"]
    assert out["chosen_by"] == "select_option:ok" and "chosen_after_enter" not in out


def test_after_an_enter_that_left_the_form_nothing_more_is_done(probe):
    page, calls, go = probe
    page["leave_on_enter"] = True
    out = go()
    assert out["stopped_at"] == "after_enter:not_on_the_creation_form"
    assert "browser_select_option" not in _tools(calls)


def test_the_verdict_names_the_way_the_page_took():
    base = {"probe": {"chosen_after_enter": [], "select": {"how": "mouse"}}, "final_read": {"chosen": ["軟體"]}}
    assert h.judge_category_probe(base, [], [], cats=["軟體"])["way_that_chose"] == "mouse_click"
    kb = {"probe": {"chosen_after_enter": ["軟體"]}, "final_read": {"chosen": ["軟體"]}}
    assert h.judge_category_probe(kb, [], [], cats=["軟體"])["way_that_chose"] == "keyboard"
    none = {"probe": {"select": {"how": "mouse"}}, "final_read": {"chosen": []}}
    assert h.judge_category_probe(none, [], [], cats=["軟體"])["way_that_chose"] == ""
