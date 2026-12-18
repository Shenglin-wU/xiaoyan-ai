"""Doing a past job again by name (2026-10-22, item 3 of the GitHub list): a work note
keeps the page steps that worked as {do, control name, kind, which of the same name},
never what was typed or chosen, and browser_steps can do a step named that way - found
on the page as it is when the step runs, refused when it is not there or not one."""

from __future__ import annotations

import pytest

from app.agent import safety, work_notes
from app.tools import browser
from app.tools.results import ToolResult

FORM = [
    {"ref": "p1", "role": "edit", "name": "表單標題"},
    {"ref": "p2", "role": "button", "name": "新增問題"},
    {"ref": "p3", "role": "edit", "name": "問題"},
    {"ref": "p4", "role": "list", "name": "問題類型"},
    {"ref": "p5", "role": "edit", "name": "問題"},
    {"ref": "p6", "role": "list", "name": "問題類型"},
    {"ref": "p7", "role": "button", "name": "發佈"},
]


@pytest.fixture
def page(monkeypatch):
    """A fake page read: each _snapshot call reads FORM (with a new revision)."""
    reads = []

    def fake_snapshot(payload):
        reads.append(payload)
        browser._remember_labels(FORM, "ref", reset=True)
        browser._LAST_READ["all"] = [dict(e) for e in FORM]
        browser._LAST_READ["revision"] = len(reads)
        return ToolResult(success=True, summary="read", data={"revision": len(reads)})

    monkeypatch.setattr(browser, "_snapshot", fake_snapshot)
    fake_snapshot({})
    reads.clear()
    return reads


def test_a_step_may_name_its_control_instead_of_a_ref():
    calls = browser.step_calls({"steps": [
        {"do": "type", "target_name": " 表單 標題 ", "text": "烤肉"},
        {"do": "select", "target_name": "問題類型", "which": "last", "label": "簡答"},
        {"do": "click", "target_name": "新增問題", "role": "Button"}]})
    assert calls == [
        ("browser_type", {"text": "烤肉", "target_name": "表單 標題"}),
        ("browser_select_option", {"label": "簡答", "target_name": "問題類型", "which": "last"}),
        ("browser_click", {"target_name": "新增問題", "target_role": "button"})]


def test_a_named_control_is_found_by_its_name_kind_and_which(page):
    call, missing = browser._find_named({"target_name": "表單標題", "text": "x"}, "type")
    assert not missing and call["target_ref"] == "p1" and "target_name" not in call
    # two lists named 問題類型: which one has to be said
    _, missing = browser._find_named({"target_name": "問題類型"}, "select")
    assert missing == "ambiguous:2"
    call, _ = browser._find_named({"target_name": "問題類型", "which": "last"}, "select")
    assert call["target_ref"] == "p6"
    call, _ = browser._find_named({"target_name": "問題", "which": "1"}, "type")
    assert call["target_ref"] == "p3"
    # a field named like a button is not the button (kind of control)
    _, missing = browser._find_named({"target_name": "新增問題", "text": "x"}, "type")
    assert missing == "not_found"
    _, missing = browser._find_named({"target_name": "不存在"}, "click")
    assert missing == "not_found"


def test_named_steps_are_found_on_a_fresh_read_after_each_step(page, monkeypatch):
    from app.tools import registry

    ran = []

    def fake(name, args):
        ran.append((name, dict(args)))
        return ToolResult(success=True, verified=True, summary="ok")

    monkeypatch.setattr(registry, "dispatch", fake)
    r = browser._steps({"steps": [
        {"do": "type", "target_name": "表單標題", "text": "烤肉報名"},
        {"do": "click", "target_name": "新增問題"},
        {"do": "type", "text": "姓名"},
        {"do": "select", "target_name": "問題類型", "which": "last", "label": "簡答"}]})
    assert r.success, r.summary
    assert [n for n, _ in ran] == ["browser_type", "browser_click", "browser_type", "browser_select_option"]
    assert ran[0][1]["target_ref"] == "p1"
    # a click found by name just now is pressed where it is, not relocated
    assert ran[1][1]["target_ref"] == "p2" and not ran[1][1].get("relocate")
    assert ran[3][1]["target_ref"] == "p6"
    # read before each named step that came after a step ran (not before the cursor typing)
    assert len(page) == 3 and all(p == {"want_vision": False} for p in page)
    # what each step was, by name only - the text typed is not in it
    replays = [s.get("replay") for s in r.data["steps"]]
    assert replays[0] == {"do": "type", "target_name": "表單標題", "role": "edit"}
    assert replays[2] == {"do": "type"}
    assert replays[3] == {"do": "select", "target_name": "問題類型", "role": "list", "which": "last"}
    assert "烤肉" not in str(replays)


def test_a_named_step_that_is_not_there_stops_and_says_so(page, monkeypatch):
    from app.tools import registry

    ran = []
    monkeypatch.setattr(registry, "dispatch",
                        lambda n, a: ran.append(n) or ToolResult(success=True, verified=True, summary="ok"))
    r = browser._steps({"steps": [
        {"do": "type", "target_name": "表單標題", "text": "x"},
        {"do": "select", "target_name": "問題類型", "label": "簡答"}]})
    assert not r.success and r.error_type == "ambiguous_element"
    assert "which" in r.error_message and ran == ["browser_type"]
    assert r.data["done"] == 1


def test_a_named_publish_button_is_never_pressed_inside_a_batch(page, monkeypatch):
    v = safety.evaluate("browser_steps", {"steps": [
        {"do": "type", "target_name": "表單標題", "text": "x"},
        {"do": "click", "target_name": "發佈"}]}, publish_authorized=True)
    assert not v["allow"] and v["reason"] == "step_needs_its_own_call" and v["step"] == 2


def test_the_control_found_is_judged_again_before_it_is_pressed(page, monkeypatch):
    """Safety judged the name it was given; the control found is judged too."""
    from app.tools import registry

    ran = []
    monkeypatch.setattr(registry, "dispatch",
                        lambda n, a: ran.append(n) or ToolResult(success=True, verified=True, summary="ok"))
    real = safety.evaluate

    def judge(tool, args, **kw):
        if args.get("target_ref") == "p2":
            return {"allow": False, "requires_confirmation": True, "risk": "medium"}
        return real(tool, args, **kw)

    monkeypatch.setattr(safety, "evaluate", judge)
    r = browser._steps({"steps": [{"do": "click", "target_name": "新增問題"}]})
    assert not r.success and r.error_type == "step_needs_its_own_call" and ran == []


def test_a_named_step_after_the_page_moved_is_still_safe_to_run():
    s = [{"do": "click", "target_ref": "e2"}, {"do": "type", "target_name": "問題", "text": "b"}]
    assert not browser._page_may_have_moved(s, 0)


def _ok(data=None):
    return ToolResult(success=True, verified=True, summary="ok", data=data or {})


def test_the_note_keeps_the_last_page_s_steps_by_name(page):
    ctx: dict = {}
    work_notes.note_call(ctx, "browser_navigate", {"url": "https://example.com/a"}, _ok())
    work_notes.note_call(ctx, "browser_click", {"target_ref": "p2"}, _ok())
    work_notes.note_call(ctx, "browser_open_prefilled", {"kind": "forms"}, _ok())
    batch = _ok({"steps": [
        {"step": 1, "success": True, "replay": {"do": "type", "target_name": "表單標題", "role": "edit"}},
        {"step": 2, "success": True, "replay": {"do": "click", "target_name": "新增問題", "role": "button"}},
        {"step": 3, "success": True, "replay": {"do": "type"}},
        {"step": 4, "success": False}]})
    work_notes.note_call(ctx, "browser_steps", {"steps": []}, batch)
    work_notes.note_call(ctx, "browser_select_option", {"target_ref": "p6", "label": "男"}, _ok())
    replay = work_notes._replay(ctx["_work_log"])
    # the first page's click is gone: the form page starts over
    assert replay == [
        {"do": "type", "target_name": "表單標題", "role": "edit"},
        {"do": "click", "target_name": "新增問題", "role": "button"},
        {"do": "type"},
        {"do": "select", "target_name": "問題類型", "role": "list", "which": "last"}]
    assert "男" not in str(replay)


def test_a_step_that_cannot_be_named_leaves_no_replay(page):
    ctx: dict = {}
    work_notes.note_call(ctx, "browser_click", {"target_ref": "p2"}, _ok())
    work_notes.note_call(ctx, "browser_click", {"target_ref": "vision:3"}, _ok())   # a picture target
    assert work_notes._replay(ctx["_work_log"]) == []


def test_the_hint_offers_the_steps_with_this_request_s_content(page):
    ctx: dict = {}
    work_notes.note_call(ctx, "browser_open_prefilled", {"kind": "forms"}, _ok())
    work_notes.note_call(ctx, "browser_type", {"target_ref": "p1", "text": "中秋烤肉報名"}, _ok())
    work_notes.note_call(ctx, "browser_click", {"target_ref": "p2"}, _ok())
    work_notes.note_call(ctx, "browser_select_option", {"target_ref": "p6", "label": "簡答"}, _ok())
    assert work_notes.remember("幫我做一個中秋烤肉報名的google表單", ctx["_work_log"], rounds=12)
    hint = work_notes.hint("幫我做一個尾牙報名的google表單")
    assert '"target_name":"新增問題"' in hint and "（這次要填的）" in hint and "（這次要選的）" in hint
    assert "中秋烤肉報名\"" not in hint and '"label":"簡答"' not in hint


def test_a_field_added_by_a_click_is_a_change_and_a_tooltip_is_not(monkeypatch):
    """「新增問題」 added a second 「問題」 field: as a set of (role, name) nothing was new,
    every working click read as none and waited ~12 s in recovery."""
    from app.browser import runtime_router as rr
    from app.browser import windows_uia_bridge as bridge

    page = [{"role": "edit", "name": "表單標題"}, {"role": "edit", "name": "問題"},
            {"role": "button", "name": "新增問題"}]
    monkeypatch.setattr(bridge, "_read_uia_document_tree",
                        lambda h, max_elements=300: {"available": True, "elements": list(page)})
    before = rr._page_names("1")
    page.append({"role": "edit", "name": "問題"})
    assert rr._page_changed(before, rr._page_names("1"))
    page.pop()
    page += [{"role": "tooltip", "name": "新增問題"}, {"role": "text", "name": "新增問題"}]
    assert not rr._page_changed(before, rr._page_names("1"))
