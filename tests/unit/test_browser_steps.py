"""browser_steps (2026-10-21): a form took one model round per field; several steps
of one page read now go in one call, each held to the ordinary tool's rules."""

from __future__ import annotations

import pytest

from app.agent import loop, requested_items, safety
from app.tools import browser
from app.tools.results import ToolResult


def test_each_step_becomes_the_ordinary_call():
    calls = browser.step_calls({"revision": 7, "steps": [
        {"do": "type", "target_ref": "e1", "text": "社區名稱"},
        {"do": "type", "text": "游標處"},
        {"do": "select", "target_ref": "e2", "label": "簡答"},
        {"do": "key", "key": "Tab"},
        {"do": "click", "target_ref": "e3"}]})
    assert calls == [
        ("browser_type", {"text": "社區名稱", "target_ref": "e1", "revision": 7}),
        ("browser_type", {"text": "游標處"}),
        ("browser_select_option", {"label": "簡答", "target_ref": "e2", "revision": 7}),
        ("browser_press_key", {"key": "Tab"}),
        ("browser_click", {"target_ref": "e3", "revision": 7})]


@pytest.mark.parametrize("steps,word", [
    ([], "空"),
    ([{"do": "drag"}], "drag"),
    ([{"do": "type", "target_ref": "e1"}], "text"),
    ([{"do": "click"}], "target_ref"),
    ([{"do": "select", "target_ref": "e1"}], "label"),
    ([{"do": "type", "text": "x"}] * (browser.MAX_STEPS + 1), "最多"),
])
def test_a_bad_step_is_named_before_anything_runs(steps, word):
    with pytest.raises(ValueError, match=word):
        browser.step_calls({"steps": steps})


def test_the_page_may_have_moved_after_a_click_select_or_key():
    s = [{"do": "type", "target_ref": "e1", "text": "a"}, {"do": "click", "target_ref": "e2"},
         {"do": "type", "target_ref": "e3", "text": "b"}]
    assert not browser._page_may_have_moved(s, 0)
    assert browser._page_may_have_moved(s, 1)
    # the last step: nothing after it to protect
    assert not browser._page_may_have_moved(s[:2], 1)
    # click or Tab into a field, then type at the cursor: the same place
    focus = [{"do": "click", "target_ref": "e2"}, {"do": "type", "text": "b"}]
    assert not browser._page_may_have_moved(focus, 0)
    tab = [{"do": "key", "key": "Tab"}, {"do": "type", "text": "b"}]
    assert not browser._page_may_have_moved(tab, 0)
    enter = [{"do": "key", "key": "Enter"}, {"do": "type", "text": "b"}]
    assert browser._page_may_have_moved(enter, 0)


def test_a_step_that_asks_the_owner_keeps_the_batch_from_running(monkeypatch):
    monkeypatch.setattr(browser, "target_label",
                        lambda params: "發佈" if params.get("target_ref") == "e9" else "標題")
    v = safety.evaluate("browser_steps", {"steps": [
        {"do": "type", "target_ref": "e1", "text": "x"},
        {"do": "click", "target_ref": "e9"}]}, publish_authorized=True)
    assert not v["allow"] and v["reason"] == "step_needs_its_own_call" and v["step"] == 2
    ok = safety.evaluate("browser_steps", {"steps": [
        {"do": "type", "target_ref": "e1", "text": "x"}, {"do": "click", "target_ref": "e2"}]})
    assert ok["allow"] and not ok["requires_confirmation"]
    closes = safety.evaluate("browser_steps", {"steps": [{"do": "key", "key": "ctrl+w"}]})
    assert not closes["allow"] and closes["step"] == 1


def test_stops_at_a_failed_step_and_keeps_what_was_done(monkeypatch):
    from app.tools import registry

    ran = []

    def fake(name, args):
        ran.append((name, args.get("text")))
        if args.get("text") == "壞":
            return ToolResult(success=False, error_type="stale_element_ref", error_message="過期",
                              data={"needs_new_snapshot": True})
        return ToolResult(success=True, summary="ok", executed=True, verified=True)

    monkeypatch.setattr(registry, "dispatch", fake)
    r = browser._steps({"steps": [{"do": "type", "target_ref": "e1", "text": "好"},
                                  {"do": "type", "target_ref": "e2", "text": "壞"},
                                  {"do": "type", "target_ref": "e3", "text": "沒做"}]})
    assert not r.success and r.executed and r.error_type == "stale_element_ref"
    assert len(ran) == 2 and r.data["typed"] == ["好"]
    assert r.data["steps"][1]["needs_new_snapshot"] and r.data["not_run"][0]["step"] == 3
    assert "第 2 步" in r.error_message and "不用重做" in r.error_message


def test_the_loop_counts_what_the_batch_typed():
    assert "browser_steps" in loop._TYPING_TOOLS and "browser_steps" in loop._DEPENDS_ON_WHERE_YOU_ARE
    saved = [{"role": "assistant", "content": [{"functionCall": {"name": "browser_steps", "args": {
        "steps": [{"do": "type", "text": "戶別"}, {"do": "click", "target_ref": "e1"},
                  {"do": "type", "text": "家長姓名"}]}}}]}]
    assert requested_items.typed_in(saved, loop._TYPING_TOOLS) == ["戶別", "家長姓名"]
    assert loop._sends_something("browser_steps", {"steps": [
        {"do": "type", "text": "問題"}, {"do": "key", "key": "Enter"}]})
    assert not loop._sends_something("browser_steps", {"steps": [{"do": "type", "text": "問題"}]})


def test_add_then_type_repeats_in_one_call(monkeypatch):
    """[type title, click 新增問題, type Q1, click 新增問題, type Q2] runs whole; the clicks
    after the page moved are relocated by name; a ref'd field after a move stops."""
    from app.tools import registry

    ran = []

    def fake(name, args):
        ran.append((name, dict(args)))
        return ToolResult(success=True, summary="ok", executed=True, verified=True)

    monkeypatch.setattr(registry, "dispatch", fake)
    r = browser._steps({"revision": 3, "steps": [
        {"do": "type", "target_ref": "e1", "text": "派對報名"},
        {"do": "click", "target_ref": "e9"}, {"do": "type", "text": "社區名稱"},
        {"do": "click", "target_ref": "e9"}, {"do": "type", "text": "戶別"}]})
    assert r.success and r.data["done"] == 5 and r.data["typed"] == ["派對報名", "社區名稱", "戶別"]
    clicks = [a for n, a in ran if n == "browser_click"]
    assert clicks[0]["relocate"] is True and clicks[1]["relocate"] is True   # both after a step

    ran.clear()
    r = browser._steps({"revision": 3, "steps": [
        {"do": "click", "target_ref": "e9"}, {"do": "type", "text": "社區名稱"},
        {"do": "type", "target_ref": "e4", "text": "不該做"}]})
    assert r.success and r.data["done"] == 2 and r.data["not_run"][0]["step"] == 3
    assert len(ran) == 2


def test_a_relocated_click_is_never_made_at_the_old_point():
    from app.tools.browser import _map_click

    assert _map_click({"target_ref": "e9", "relocate": True})["relocate"] is True
    assert "relocate" not in _map_click({"target_ref": "e9"})


def test_a_list_that_went_stale_is_chosen_again(monkeypatch):
    import importlib.util

    from app.browser import windows_uia_bridge as live

    # conftest replaces the live module's desktop actions; a separate copy keeps the wrapper.
    spec = importlib.util.spec_from_file_location("bridge_copy", live.__file__)
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    answers = [{"success": False, "error": "error:COMError"}, {"success": True, "verified": True}]
    monkeypatch.setattr(bridge, "_select_in_page_list_once", lambda *a: answers.pop(0))
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert bridge.select_in_page_list("1", {}, "簡答")["verified"]


def test_a_field_that_went_stale_is_filled_again():
    import importlib.util

    from app.browser import windows_uia_bridge as live

    spec = importlib.util.spec_from_file_location("bridge_copy2", live.__file__)
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    answers = [{"success": False, "error": "error:COMError"}, {"success": True, "verified": True}]
    bridge._set_page_element_value_once = lambda *a: answers.pop(0)
    import time as _t
    real = _t.sleep
    _t.sleep = lambda s: None
    try:
        assert bridge.set_page_element_value("1", {}, "標題")["verified"]
    finally:
        _t.sleep = real


def test_a_single_fill_on_a_page_of_fields_points_at_the_batch_once():
    browser._LAST_READ.update(edits=6, tipped=False)
    first = browser._batch_tip("已輸入文字。")
    assert "browser_steps" in first and "6 個輸入欄位" in first
    assert browser._batch_tip("已輸入文字。") == "已輸入文字。"     # once per page read
    browser._LAST_READ.update(edits=1, tipped=False)               # a search box: no tip
    assert browser._batch_tip("已輸入文字。") == "已輸入文字。"


def test_a_page_list_s_options_are_read_in_the_owner_s_browser(monkeypatch):
    from app.browser import runtime_router as rr
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(rr, "_OBS", {"revision": 4, "fused_elements": [
        {"source": "uia", "ref": "page:0:9", "role": "list", "name": "問題類型"}]})
    monkeypatch.setattr(rr.uia, "focus", lambda h: {"foreground": True})
    monkeypatch.setattr(bridge, "list_page_options",
                        lambda h, t: {"success": True, "options": ["簡答", "詳答"], "current": "簡答"})
    r = rr._options_of_target("1", {"target_ref": "page:0:9", "revision": 4})
    assert r["success"] and r["count"] == 2 and r["current"] == "簡答"
    assert rr._options_of_target("1", {"target_ref": "page:0:9", "revision": 3})["error_type"] == "stale_element_ref"


def test_enter_after_typing_into_a_send_box_asks_like_the_single_calls(monkeypatch):
    """[type 「傳送訊息…」 box, key Enter] sent unasked; one call at a time it asked."""
    monkeypatch.setattr(browser, "target_label",
                        lambda params: {"e5": "傳送訊息…", "e6": "搜尋"}.get(params.get("target_ref"), ""))
    sends = safety.evaluate("browser_steps", {"steps": [
        {"do": "type", "target_ref": "e5", "text": "晚點到"}, {"do": "key", "key": "Enter"}]})
    assert not sends["allow"] and sends["reason"] == "step_needs_its_own_call" and sends["step"] == 2
    search = safety.evaluate("browser_steps", {"steps": [
        {"do": "type", "target_ref": "e6", "text": "天氣"}, {"do": "key", "key": "Enter"}]})
    assert search["allow"]
