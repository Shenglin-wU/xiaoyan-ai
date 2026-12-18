"""A long web job was 「act, look, act, look」 (owner, 2026-11-12: 「先做網頁長任務」).

Measured on the installed copy: 47 model rounds for 45 tool calls, every second one a
browser_snapshot, and every page read 2.4 s. Two changes: the page is read with UIA's own
cache (the properties come with the search), and the page as it is AFTER an action comes
back with that action's result, so the next round acts at once.
"""
from __future__ import annotations

import json

import pytest

from app.agent import context_compaction as cc
from app.browser import runtime_router as rr
from app.browser import windows_uia_bridge as bridge
from app.tools import browser
from app.tools import results


# -- the read itself -----------------------------------------------------------------------
class _Cached:
    """An element whose properties came with the search: only Cached* answers."""

    def __init__(self, control_type, name, *, offscreen=False, value="", password=False, aria="", expands=False,
                 aria_role=""):
        self.CachedControlType, self.CachedName, self.CachedIsOffscreen = control_type, name, offscreen
        self.CachedAutomationId, self.CachedIsEnabled = "", True
        self.CachedHasKeyboardFocus, self.CachedIsKeyboardFocusable = False, True
        self.CachedIsPassword = password
        self._values = {bridge._VALUE_VALUE_ID: value, bridge._ARIA_PROPERTIES_ID: aria,
                        bridge._HAS_EXPAND_COLLAPSE_ID: expands, bridge._ARIA_ROLE_ID: aria_role}

    class _Box:
        left, top, right, bottom = 10, 20, 110, 50

    CachedBoundingRectangle = _Box()

    def GetCachedPropertyValue(self, property_id):
        return self._values.get(property_id)

    def __getattr__(self, name):
        if name.startswith("Current"):
            raise AssertionError("a cached element was asked across the process: " + name)
        raise AttributeError(name)


def test_a_cached_element_is_read_without_asking_the_browser_again():
    node = bridge._node(_Cached(50000, "送出"), "page:0:1", cached=True)
    assert node["role"] == "button" and node["name"] == "送出" and node["bounds"] == [10, 20, 110, 50]
    assert node["visible"] and node["enabled"] and node["clickable_point"]


def test_a_cached_field_keeps_its_value_and_a_password_is_never_read():
    held = bridge._node(_Cached(50004, "表單標題", value="  聖誕派對報名  "), "page:0:2", cached=True)
    secret = bridge._node(_Cached(50004, "密碼", value="hunter2", password=True), "page:0:3", cached=True)
    chooser = bridge._node(_Cached(50003, "類別", aria="haspopup=listbox;expanded=false"), "page:0:4", cached=True)
    assert held["value"] == "聖誕派對報名" and "suggests" not in held
    assert secret["value"] == ""
    assert chooser["suggests"] is True


def test_an_offered_choice_is_named_as_one_from_the_cache():
    option = bridge._node(_Cached(50007, "房地產經紀人", aria_role="option"), "page:0:5", cached=True)
    assert option["role"] == "option"


def test_a_browser_that_refuses_the_cache_is_read_as_before():
    class Scope:
        def FindAllBuildCache(self, *_):
            raise OSError("not supported")

        def FindAll(self, scope, condition):
            return "every element, uncached"

    class Uia:
        def CreateCacheRequest(self):
            raise OSError("no cache requests here")

        def CreateTrueCondition(self):
            return "true"

        def CreatePropertyCondition(self, *_):
            return "on screen"

    assert bridge._descendants(Uia(), Scope(), on_screen=True) == ("every element, uncached", False)


# -- the page after an action ----------------------------------------------------------------
class _Runtime:
    """Stands in for the browser runtime: every action succeeds; each page read lists the
    controls of the next entry in `pages` (the last one repeats)."""

    def __init__(self, pages):
        self.pages, self.calls, self.revision = list(pages), [], 10

    def execute(self, action, payload=None, timeout=30):
        self.calls.append((action, dict(payload or {})))
        if action == "snapshot":
            self.revision += 1
            names = self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]
            return {"success": True, "revision": self.revision, "relevant_elements_count": len(names),
                    "groups": {"primary_actions": [{"ref": f"page:0:{i}", "role": "button", "name": n}
                                                   for i, n in enumerate(names)]}}
        return {"success": True, "verified": True, "verification_evidence": ["page_changed"]}

    def reads(self):
        return [p for a, p in self.calls if a == "snapshot"]


@pytest.fixture()
def runtime(monkeypatch):
    def install(pages):
        fake = _Runtime(pages)
        monkeypatch.setattr(browser.runtime_router, "execute", fake.execute)
        monkeypatch.setattr(browser.runtime_router, "page_controls", lambda: [])
        monkeypatch.setattr(browser.runtime_router, "runtime_mode", lambda: rr.EXISTING_UIA)
        monkeypatch.setattr(browser, "_SETTLE_GAP_S", 0.0)
        monkeypatch.setattr(browser, "_called_by_the_loop", lambda: True)
        return fake
    return install


def test_a_click_comes_back_with_the_page_as_it_is_afterwards(runtime):
    fake = runtime([["新增問題", "傳送"]])

    result = browser._then_the_page(browser._click, looks=3)({"target_ref": "page:0:0"})

    after = result.data["page_after"]
    assert result.success and [e["name"] for e in after["groups"]["primary_actions"]] == ["新增問題", "傳送"]
    assert after["revision"] == fake.revision and "still_changing" not in after
    # Read by accessibility alone, and marked as the page after an action: two reads that
    # agree, then it is at rest.
    assert fake.reads() == [{"want_vision": False, "after_action": True}] * 2
    assert "elements" not in after                              # what the model never sees stays out


def test_a_page_still_changing_is_read_until_it_rests_or_said_to_be_changing(runtime):
    fake = runtime([["載入中"], ["問題"], ["問題", "選項"], ["問題", "選項", "新增選項"]])
    result = browser._then_the_page(browser._click, looks=3)({"target_ref": "page:0:0"})
    assert len(fake.reads()) == 3 and result.data["page_after"]["still_changing"] is True

    fake = runtime([["載入中"], ["問題"], ["問題"]])
    result = browser._then_the_page(browser._click, looks=3)({"target_ref": "page:0:0"})
    assert len(fake.reads()) == 3 and "still_changing" not in result.data["page_after"]


def test_typing_reads_the_page_once(runtime):
    fake = runtime([["標題"]])
    monkeypatch_type = browser._then_the_page(lambda payload: results.ok("已輸入", {"typed": "x"}, executed=True))
    result = monkeypatch_type({"text": "x"})
    assert len(fake.reads()) == 1 and result.data["typed"] == "x" and "page_after" in result.data


def test_a_failure_about_the_page_brings_the_page_and_one_that_is_not_does_not(runtime):
    fake = runtime([["刪除"]])
    stale = browser._then_the_page(lambda p: results.fail("stale_element_ref", "頁面已經改變"))({})
    assert not stale.success and stale.data["page_after"]["groups"]
    before = len(fake.reads())
    stopped = browser._then_the_page(lambda p: results.fail("cancelled", "使用者要停"))({})
    assert len(fake.reads()) == before and not (stopped.data or {}).get("page_after")


def test_inside_a_batch_and_in_the_test_browser_nothing_extra_is_read(runtime, monkeypatch):
    fake = runtime([["a"]])
    token = browser._NO_PAGE_AFTER.set(True)                     # what browser_steps sets around its steps
    try:
        inside = browser._then_the_page(browser._click, looks=3)({"target_ref": "page:0:0"})
    finally:
        browser._NO_PAGE_AFTER.reset(token)
    assert fake.reads() == [] and "page_after" not in (inside.data or {})

    monkeypatch.setattr(browser.runtime_router, "runtime_mode", lambda: rr.ISOLATED)
    isolated = browser._then_the_page(browser._click, looks=3)({"target_ref": "page:0:0"})
    assert fake.reads() == [] and "page_after" not in (isolated.data or {})   # its refs die with a new read


def test_a_fixed_route_that_uses_the_tool_pays_for_no_read(runtime, monkeypatch):
    """Opening YouTube by the quick route calls browser_open_new_tab too; nobody there
    reads a page, and the read would only slow it down."""
    from app.agent import progress_bus

    fake = runtime([["a"]])
    monkeypatch.undo()                                           # the real 「called by the loop」 check
    monkeypatch.setattr(browser.runtime_router, "execute", fake.execute)
    monkeypatch.setattr(browser.runtime_router, "page_controls", lambda: [])
    monkeypatch.setattr(browser.runtime_router, "runtime_mode", lambda: rr.EXISTING_UIA)
    monkeypatch.setattr(browser, "_SETTLE_GAP_S", 0.0)

    outside = browser._then_the_page(browser._click, looks=3)({"target_ref": "page:0:0"})
    assert fake.reads() == [] and "page_after" not in (outside.data or {})

    with progress_bus.tool_scope(progress_bus.NULL_EMITTER, "browser_click"):   # as the loop does
        inside = browser._then_the_page(browser._click, looks=3)({"target_ref": "page:0:0"})
    assert len(fake.reads()) == 2 and "page_after" in inside.data


def test_the_action_tools_are_registered_with_the_page_after():
    from app.tools import registry

    registry.ensure_loaded()
    for name in ("browser_click", "browser_type", "browser_press_key", "browser_select_option", "browser_set_field",
                 "browser_steps", "browser_navigate", "browser_open_new_tab", "browser_switch_tab", "browser_wait",
                 "browser_click_candidate"):
        assert hasattr(registry.get(name).handler, "__wrapped__"), name
    assert not hasattr(registry.get("browser_snapshot").handler, "__wrapped__")
    assert "page_after" in registry.get("browser_snapshot").description


# -- which read a ref belongs to ---------------------------------------------------------------
def _uia(ref, name, top, role="button", rid=None):
    """A fused UIA element in the shape the perception hub really gives (captured live,
    tests/fixtures/uia_captured_form_20261128.json): the name under `label` AND `name`, and
    the node's RuntimeId. The old fake had only `name`, the real one only `label`, and the
    ref checks read `name` - every test passed while every real name was "" (2026-11-28)."""
    return {"source": "uia", "ref": ref, "role": role, "name": name, "label": name,
            "bounds": [10, top, 110, top + 30], "clickable_point": [60, top + 15],
            "enabled": True, "visible": True, "automation_id": "", "keyboard_focusable": True,
            "scope": "web_content", "coordinate_space": "screen",
            "runtime_id": rid if rid is not None else f"42,7,4,6,1,{ref.rsplit(':', 1)[-1]}"}


def test_the_page_after_an_action_is_not_what_the_model_saw_until_its_next_round(monkeypatch):
    """Two calls made in ONE round both mean the read before them. The read taken after
    the first call must not become 「the read the model saw」 for the second: its ref would
    be read against a page the model never looked at."""
    monkeypatch.setattr(rr, "runtime_mode", lambda: rr.ISOLATED)
    monkeypatch.setattr(rr.worker_service, "execute",
                        lambda action, payload, timeout=30: {"success": True, "revision": payload["as"]})
    monkeypatch.setitem(rr._SEEN, "revision", None)
    monkeypatch.setitem(rr._SEEN, "pending", None)
    monkeypatch.setitem(rr._SEEN, "controls", {})

    rr.execute("snapshot", {"as": 5})
    assert rr._revision_of({}) == 5
    rr.execute("snapshot", {"as": 6, "after_action": True})
    assert rr._revision_of({}) == 5                              # still the read the model saw
    rr.model_saw_latest_read()
    assert rr._revision_of({}) == 6
    rr.execute("snapshot", {"as": 7, "after_action": True})
    rr.execute("snapshot", {"as": 8})                            # the model asked to look itself
    rr.model_saw_latest_read()
    assert rr._revision_of({}) == 8                              # the older pending read is not brought back


def test_a_ref_of_the_earlier_read_is_pointed_at_the_same_control_in_the_new_one(monkeypatch):
    monkeypatch.setitem(rr._SEEN, "controls", {})
    monkeypatch.setitem(rr._SEEN, "revision", 5)
    monkeypatch.setitem(rr._OBS, "fused_elements", [_uia("page:0:4", "新增問題", 300, rid="r-add"),
                                                    _uia("page:0:9", "傳送", 500, rid="r-send")])
    monkeypatch.setitem(rr._OBS, "revision", 5)
    rr._remember_read(5)
    # Read again after an action: a new question appeared above, so every position moved -
    # the same nodes (the same RuntimeIds) at new refs.
    monkeypatch.setitem(rr._OBS, "fused_elements",
                        [_uia("page:0:2", "問題", 200, role="edit", rid="r-new"),
                         _uia("page:0:6", "新增問題", 300, rid="r-add"),
                         _uia("page:0:11", "傳送", 500, rid="r-send")])
    monkeypatch.setitem(rr._OBS, "revision", 6)

    moved = rr._carry_ref_forward({"target_ref": "page:0:9"})

    assert moved["target_ref"] == "page:0:11" and moved["revision"] == 6
    assert rr._ref_still_means(moved["revision"], moved["target_ref"])


def test_a_control_that_is_not_the_same_node_keeps_the_strict_rule(monkeypatch):
    monkeypatch.setitem(rr._SEEN, "controls", {})
    monkeypatch.setitem(rr._SEEN, "revision", 5)
    monkeypatch.setitem(rr._OBS, "fused_elements",
                        [_uia("page:0:4", "刪除", 200, rid="r1"), _uia("page:0:7", "刪除", 260, rid="r2"),
                         _uia("page:0:9", "傳送", 500, rid="r-send")])
    monkeypatch.setitem(rr._OBS, "revision", 5)
    rr._remember_read(5)
    # The first row was deleted: the second row's 「刪除」 moved up into its place - same kind,
    # same name, same spot, another node. 「傳送」 was drawn anew somewhere else.
    monkeypatch.setitem(rr._OBS, "fused_elements", [_uia("page:0:3", "刪除", 200, rid="r2"),
                                                    _uia("page:0:8", "傳送", 640, rid="r-send-2")])
    monkeypatch.setitem(rr._OBS, "revision", 6)

    deleted_row = {"target_ref": "page:0:4"}
    redrawn = {"target_ref": "page:0:9"}
    assert rr._carry_ref_forward(deleted_row) is deleted_row
    assert rr._carry_ref_forward(redrawn) is redrawn
    assert not rr._ref_still_means(5, "page:0:4")
    # The second row's own ref follows its node (r2) to where it is now.
    assert rr._carry_ref_forward({"target_ref": "page:0:7"}) == {"target_ref": "page:0:3", "revision": 6}
    assert rr._carry_ref_forward({"target_ref": "vis:3"})["target_ref"] == "vis:3"    # not a page ref


# -- a long job does not carry every page it was sent ------------------------------------------
def _view(n):
    return {"revision": n, "groups": {"forms": [{"ref": f"page:0:{i}", "role": "edit", "name": f"欄位{i}"}
                                              for i in range(30)]}}


def _acted(n):
    return {"success": True, "summary": f"已點擊 {n}", "executed": True, "data": {"ref": "page:0:1", "page_after": _view(n)}}


def test_old_pages_after_actions_go_and_what_was_done_stays_gemini_shape():
    msgs = [{"role": "user", "parts": [{"text": "幫我建表單"}]}]
    msgs.append({"role": "user", "parts": [{"functionResponse": {
        "name": "browser_snapshot", "response": {"success": True, "data": _view(0)}}}]})
    for n in range(1, 6):
        msgs.append({"role": "model", "parts": [{"functionCall": {"name": "browser_click", "args": {}}}]})
        msgs.append({"role": "user", "parts": [{"functionResponse": {"name": "browser_click", "response": _acted(n)}}]})
    msgs.append({"role": "model", "parts": [{"text": "下一步"}]})

    done = cc.stub_old_page_reads(msgs)

    answers = [m["parts"][0]["functionResponse"]["response"] for m in msgs
               if m["role"] == "user" and "functionResponse" in m["parts"][0]]
    assert done == 4                                             # the first read and three pages after
    assert answers[0]["stale"] is True
    assert [isinstance(a["data"]["page_after"], dict) for a in answers[1:]] == [False, False, False, True, True]
    assert all(a["summary"].startswith("已點擊") and a["data"]["ref"] == "page:0:1" for a in answers[1:])
    assert cc.stub_old_page_reads(msgs) == 0                     # done once


def test_old_pages_after_actions_go_in_the_openai_shape_too():
    msgs = [{"role": "user", "content": "幫我建表單"}]
    for n in range(1, 5):
        msgs.append({"role": "assistant", "tool_calls": [{"id": f"c{n}", "function": {"name": "browser_type"}}]})
        msgs.append({"role": "tool", "tool_call_id": f"c{n}", "content": json.dumps(_acted(n), ensure_ascii=False)})
    msgs.append({"role": "assistant", "content": "下一步"})

    assert cc.stub_old_page_reads(msgs) == 2

    kept = [json.loads(m["content"]) for m in msgs if m.get("role") == "tool"]
    assert [isinstance(k["data"]["page_after"], dict) for k in kept] == [False, False, True, True]
    assert kept[0]["data"]["page_after"] == cc.PAGE_AFTER_NOTE and kept[0]["summary"] == "已點擊 1"


def test_the_round_the_model_has_not_seen_keeps_its_page():
    msgs = [{"role": "user", "parts": [{"text": "幫我建表單"}]}]
    for n in range(1, 4):
        msgs.append({"role": "model", "parts": [{"functionCall": {"name": "browser_click", "args": {}}}]})
        msgs.append({"role": "user", "parts": [{"functionResponse": {"name": "browser_click", "response": _acted(n)}}]})
    cc.stub_old_page_reads(msgs)                                 # the last message is not answered yet
    answers = [m["parts"][0]["functionResponse"]["response"] for m in msgs if "functionResponse" in m["parts"][0]]
    assert isinstance(answers[-1]["data"]["page_after"], dict)


# ---- found by running a form job live (2026-11-12) ---------------------------------------------
def test_asking_for_a_debuggable_browser_that_is_not_there_costs_nothing_the_second_time(monkeypatch):
    """Two of the 2.4 seconds every page read took: with no debuggable browser (the usual
    case) the probe waited a whole second to be refused, and one read asked twice."""
    import socket
    import time

    from app.browser import cdp_connector
    from app.browser import user_profile_connector as upc

    spare = socket.socket()
    spare.bind(("127.0.0.1", 0))
    port = spare.getsockname()[1]
    spare.close()                                               # nothing listens here now
    started = time.perf_counter()
    assert upc.detect_cdp_endpoint(port) is None
    assert time.perf_counter() - started < 0.6

    asked = {"n": 0}

    def detect(port=9222, **kw):
        asked["n"] += 1
        return None

    monkeypatch.setattr(upc, "detect_cdp_endpoint", detect)
    cdp_connector.forget_no_endpoint(port)
    assert cdp_connector.endpoint(port) is None and cdp_connector.endpoint(port) is None
    assert asked["n"] == 1                                      # remembered for a moment
    cdp_connector.forget_no_endpoint(port)                      # a debuggable browser was just started
    cdp_connector.endpoint(port)
    assert asked["n"] == 2
    cdp_connector.forget_no_endpoint(port)


def test_a_comma_ends_a_list_joined_by_the_enumeration_mark():
    """「…姓名、電話、參加人數，最後按建立表單」: the third item was 「參加人數，最後按建立表單」,
    nothing typed could cover it, and a finished form was sent back twice."""
    from app.agent import requested_items

    said = "另外新增三個問題：姓名、電話、參加人數，最後按建立表單。"
    assert requested_items.listed_items(said) == ["姓名", "電話", "參加人數"]
    assert requested_items.missing(requested_items.listed_items(said), ["姓名", "電話", "參加人數"]) == []
    assert requested_items.listed_items("要有社區名稱、戶別、家長姓名、備註等欄位")[-1] == "備註"


def test_a_control_pressed_through_accessibility_is_not_clicked_again(monkeypatch):
    """「建立表單」 pressed on a form already made: nothing changed because there was nothing
    to change, and the recovery ladder clicked it again by other means - ten more seconds
    and a second submission."""
    from app.browser import existing_browser_executor as uia_exec
    from app.browser import visible_click_recovery as vcr
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(uia_exec, "verify_foreground", lambda handle: {"window_title": "表單", "foreground": True})
    monkeypatch.setattr(uia_exec, "focus", lambda *a, **k: {"foreground": True})
    monkeypatch.setattr(rr.time, "sleep", lambda *a, **k: None)
    monkeypatch.setattr(rr, "_page_names", lambda handle: frozenset({("button", "建立表單", 1)}))
    monkeypatch.setattr(rr, "_action_gate_error", lambda *a, **k: None)
    monkeypatch.setattr(bridge, "invoke_page_element", lambda *a, **k: {"success": True})
    monkeypatch.setattr(vcr, "recover", lambda *a, **k: (_ for _ in ()).throw(AssertionError("clicked again")))

    res = rr._click_accessibility_candidate(
        "111", {"source": "uia", "ref": "page:0:9", "role": "button", "name": "建立表單",
                "bounds": [10, 10, 110, 40], "clickable_point": [60, 25]}, {})

    assert res["success"] and res["verified"] is False and res["verification_evidence"] == ["uia_invoke"]


def test_what_stands_in_the_way_is_read_in_the_owners_browser(monkeypatch):
    """It answered needs_richer_page_access there: a failed step that ended a finished job
    「部分完成」."""
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(bridge, "page_elements_for_window", lambda handle, **kw: {"elements": [
        {"role": "window", "name": "確定要離開嗎", "ref": "page:0:3", "visible": True},
        {"role": "button", "name": "離開", "ref": "page:0:4", "visible": True, "clickable_point": [5, 5]}]})

    got = rr._inspect_dialogs_uia("111")

    assert got["success"] and [d["name"] for d in got["page_dialogs"]] == ["確定要離開嗎"]
    monkeypatch.setattr(bridge, "page_elements_for_window", lambda handle, **kw: {"elements": [
        {"role": "button", "name": "建立表單", "ref": "page:0:1", "visible": True}]})
    assert rr._inspect_dialogs_uia("111")["page_dialogs"] == []


@pytest.mark.parametrize("reply,claims", [
    ("表單已送出並成功建立。", False),                       # a page was submitted, nobody was written to
    ("已經幫你把報名表送出了。", False),
    ("已成功將訊息傳送給「測試聯絡人」！", True),
    ("我已經把信寄給王經理了。", True),
    ("申請已送出，訊息也已經傳給主管了。", True),
])
def test_a_form_that_was_submitted_is_not_a_message_that_was_sent(reply, claims):
    from app.agent import completion_claim

    assert completion_claim.claims_a_message_sent(reply) is claims


def test_a_point_seen_in_the_picture_is_a_point_on_the_screen(monkeypatch):
    """The hub asked a mapper that never existed, so a looked-at target's point stayed in
    the picture's own pixels: right only for a window at the screen's corner, 1,900 pixels
    off for a browser on a left-hand monitor."""
    from app.browser import page_visual_observer as pvo
    from app.browser import perception_hub

    monkeypatch.setattr(pvo, "observe", lambda goal, handle="": {
        "available": True,
        "clickable_targets": [{"id": "mark:002", "label": "愛心按鈕", "role": "button", "bounds": [202, 247, 298, 344]}],
        "capture": {"origin": (-1928, -8), "size": (1936, 1056), "image_size": (1936, 1056)}})

    seen, _reason, _obs = perception_hub._from_vision("按愛心按鈕", handle="111")

    assert seen[0]["clickable_point"] == [-1678, 287]            # the middle of the box, on the screen
    assert seen[0]["bounds"] == [202, 247, 298, 344]             # the box itself stays the picture's


def test_a_page_with_nothing_left_to_press_can_still_be_checked(monkeypatch):
    """After a post goes out the page holds a feed and a notice. With no picture model on
    hand every look after the press failed, the check was skipped, and a post that had gone
    out was reported 「還沒有看到平台確認」."""
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(bridge, "page_elements_for_window", lambda handle, **kw: {"elements": [
        {"ref": "page:0:1", "role": "text", "name": "小言發文測試：週末看房重點整理"},
        {"ref": "page:0:2", "role": "text", "name": "貼文已分享"}]})
    read = rr._plain_page_read("111")
    assert read["success"] and [e["name"] for e in read["groups"]["other"]] == ["小言發文測試：週末看房重點整理", "貼文已分享"]

    monkeypatch.setattr(bridge, "page_elements_for_window", lambda handle, **kw: {"elements": []})
    assert rr._plain_page_read("111") is None


# ---- a second review, of this round itself (before 0.1.93) ------------------------------------
def test_the_names_of_this_rounds_refs_are_not_replaced_by_the_page_after(runtime, monkeypatch):
    """One round: [click 表情符號, type into 「傳送訊息給王小明」, Enter]. The click's page read
    replaced the names every ref is judged by, so the typing was noted as into 「搜尋表情
    符號」 - and Enter, which asks first in a message box, ran unasked."""
    monkeypatch.setattr(browser, "_whose_turn", lambda: "conv-1")
    browser._PENDING_READ.clear()
    browser._take_up({"labelled": [{"ref": "page:0:7", "role": "edit", "name": "傳送訊息給王小明"},
                                   {"ref": "page:0:3", "role": "button", "name": "表情符號"}],
                      "all": [], "revision": 4, "edits": 1}, new_look=True)
    fake = runtime([["搜尋表情符號", "笑臉"]])                       # after the click: a picker, other refs
    fake.execute_snapshot = None

    def read_with_other_names(action, payload=None, timeout=30):
        if action == "snapshot":
            fake.calls.append((action, dict(payload or {})))
            fake.revision += 1
            return {"success": True, "revision": fake.revision, "relevant_elements_count": 2,
                    "groups": {"forms": [{"ref": "page:0:7", "role": "edit", "name": "搜尋表情符號"}],
                               "primary_actions": [{"ref": "page:0:3", "role": "button", "name": "笑臉"}]}}
        return {"success": True, "verified": True}

    monkeypatch.setattr(browser.runtime_router, "execute", read_with_other_names)

    clicked = browser._then_the_page(browser._click, looks=3)({"target_ref": "page:0:3"})

    assert "page_after" in clicked.data
    assert browser.target_label({"target_ref": "page:0:7"}) == "傳送訊息給王小明"      # still this round's read
    browser._note_acted({"target_ref": "page:0:7"})
    assert browser.last_target_label() == "傳送訊息給王小明"
    assert browser.target_name({"target_ref": "page:0:3"}) == "表情符號"                # what the work note keeps

    monkeypatch.setattr(browser, "_whose_turn", lambda: "another-conversation")
    browser.new_model_round()                                                           # a routine's round
    assert browser.target_label({"target_ref": "page:0:7"}) == "傳送訊息給王小明"
    monkeypatch.setattr(browser, "_whose_turn", lambda: "conv-1")
    browser.new_model_round()                                                           # this turn's next round
    assert browser.target_label({"target_ref": "page:0:7"}) == "搜尋表情符號"
    assert not browser._PENDING_READ


def test_the_batching_tip_is_given_once_per_look_the_model_asked_for():
    browser._PENDING_READ.clear()
    browser._take_up({"labelled": [], "all": [], "revision": 1, "edits": 4}, new_look=True)
    assert "browser_steps" in browser._batch_tip("已輸入")
    browser._take_up({"labelled": [], "all": [], "revision": 2, "edits": 4}, new_look=False)   # a page after an action
    assert browser._batch_tip("已輸入") == "已輸入"
    browser._take_up({"labelled": [], "all": [], "revision": 3, "edits": 4}, new_look=True)
    assert "browser_steps" in browser._batch_tip("已輸入")


def test_what_a_click_opened_is_still_named_after_the_page_settles(monkeypatch):
    """The page is read until two reads agree, and each read compared itself with the one
    just before: by the last look nothing 「had appeared」, and the upload dialog a click
    opened was neither named nor put first under the cap."""
    from app.browser import browser_accessibility_reader as reader

    before = [{"role": "button", "name": "上傳影片", "ref": "page:0:1"}] + [
        {"role": "button", "name": f"按鈕{i}", "ref": f"page:0:{i + 2}"} for i in range(30)]
    after = before + [{"role": "button", "name": "選取檔案", "ref": "page:0:40"}]
    pages = iter([before, after, after, after])
    monkeypatch.setattr(reader.uia, "page_elements_for_window",
                        lambda handle, **kw: {"available": True, "elements": next(pages)})
    reader._LAST_SEEN.pop("777", None)

    reader.read_page("777")                                      # the look before the click
    with reader.since_before_the_action():
        first = reader.read_page("777")
        settled = reader.read_page("777")
    assert first["just_appeared"] == ["選取檔案"] and settled["just_appeared"] == ["選取檔案"]
    assert settled["groups"]["primary_actions"][0]["name"] == "選取檔案"     # first under the cap
    assert reader.read_page("777")["just_appeared"] == []        # a later look: nothing new since


def test_a_page_that_did_not_move_keeps_every_ref_of_the_earlier_read(monkeypatch):
    """Typing into a field does not move a page. After it the page was read again, and a
    second call of the round for a control without a name of its own - 「問題」, 「刪除」 -
    was refused as stale."""
    page = [_uia("page:0:4", "問題", 200, role="edit"), _uia("page:0:6", "問題", 260, role="edit"),
            _uia("page:0:8", "", 320, role="edit"), _uia("page:0:9", "刪除", 380), _uia("page:0:12", "刪除", 440)]
    monkeypatch.setitem(rr._SEEN, "controls", {})
    monkeypatch.setitem(rr._SEEN, "revision", 5)
    monkeypatch.setitem(rr._OBS, "fused_elements", page)
    monkeypatch.setitem(rr._OBS, "revision", 5)
    rr._remember_read(5)
    monkeypatch.setitem(rr._OBS, "fused_elements", [dict(e) for e in page])
    monkeypatch.setitem(rr._OBS, "revision", 7)

    for ref in ("page:0:6", "page:0:8", "page:0:12"):
        moved = rr._carry_ref_forward({"target_ref": ref})
        assert moved == {"target_ref": ref, "revision": 7}
        assert rr._ref_still_means(moved["revision"], moved["target_ref"])
    # One row gone: the page moved, and the gone row's ref is not carried to a same-named one.
    monkeypatch.setitem(rr._OBS, "fused_elements", [dict(e) for e in page[:3]] + [_uia("page:0:9", "刪除", 380)])
    kept = {"target_ref": "page:0:12"}
    assert rr._carry_ref_forward(kept) is kept


def test_the_looks_while_a_page_settles_do_not_push_out_the_read_the_model_saw(monkeypatch):
    monkeypatch.setattr(rr, "runtime_mode", lambda: rr.ISOLATED)
    monkeypatch.setattr(rr.worker_service, "execute",
                        lambda action, payload, timeout=30: {"success": True, "revision": payload["as"]})
    monkeypatch.setitem(rr._SEEN, "revision", None)
    monkeypatch.setitem(rr._SEEN, "pending", None)
    monkeypatch.setitem(rr._SEEN, "controls", {})
    monkeypatch.setitem(rr._OBS, "fused_elements", [_uia("page:0:1", "送出", 100)])

    rr.execute("snapshot", {"as": 1})
    for n in range(2, 14):                                       # four actions, three looks each
        rr.execute("snapshot", {"as": n, "after_action": True})

    assert sorted(rr._SEEN["controls"]) == [1, 13]               # what was seen, and the newest look


def test_the_publish_button_is_looked_up_by_the_ref_it_was_found_under():
    """A ref moved on to the current read named the button's neighbour: approved 「發佈」,
    pressed 「排定時間」."""
    assert "commit_action" not in rr._ACTS_ON_A_READ_CONTROL
    assert "find_primary_commit_action" not in rr._ACTS_ON_A_READ_CONTROL
    assert {"act_by_ref", "select_option"} <= rr._ACTS_ON_A_READ_CONTROL


def test_a_sign_in_wall_on_the_page_after_an_action_is_seen_by_the_post_tracker():
    from app.agent import loop

    ctx: dict = {}
    result = results.ok("已開啟", {"page_after": {"obstruction": {"reason": "login_required"}}}, executed=True)
    loop._track_publish(ctx, "conv-1", "browser_open_new_tab", result)
    assert ctx["publish"]["login_required"] is True


def test_a_link_keeps_the_second_try_and_a_button_does_not():
    assert rr._harmless_to_press_again({"role": "link", "name": "下一頁"})
    assert rr._harmless_to_press_again({"role": "tabitem", "name": "設定"})
    assert not rr._harmless_to_press_again({"role": "button", "name": "新增問題"})
    assert not rr._harmless_to_press_again({"role": "button", "name": "加入購物車"})


def test_a_page_that_cannot_be_read_is_not_a_page_with_nothing_in_the_way(monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(bridge, "page_elements_for_window", lambda handle, **kw: {"elements": []})
    got = rr._inspect_dialogs_uia("111")
    assert got["success"] is False and got["error_type"] == "page_understanding_unavailable"


@pytest.mark.parametrize("reply", ["已經把報名表傳給老師了。", "查詢結果已經傳給你老婆了。", "申請書已經寄給房東了。"])
def test_something_sent_to_a_person_is_a_send_whatever_it_was(reply):
    from app.agent import completion_claim

    assert completion_claim.claims_a_message_sent(reply)

