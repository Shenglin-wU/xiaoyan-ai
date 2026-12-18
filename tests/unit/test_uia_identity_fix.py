"""UIA identity fix (2026-11-28, docs/Xiaoyan_UIA_Identity_Criteria_20261128.md).

A page read that stopped at its cap made a control 「the only one」; old refs were carried by
kind and place alone because the names compared were always ""; a click that could not find
its control again fell back to the mouse at the old point. These tests drive the real code
over a fake UIA tree shaped like Chrome's (documents inside documents, RuntimeIds)."""

from __future__ import annotations

import pytest

from app.browser import page_element
from app.browser import runtime_router as rr
from app.browser import windows_uia_bridge as bridge
from app.tools import browser as browser_tool

# conftest puts refusals in place of these for unit tests; the real ones are tested here
# over a fake tree, never the screen.
_REAL_CENSUS = bridge.page_census
_REAL_INVOKE = bridge.invoke_page_element
_REAL_SET_VALUE = bridge.set_page_element_value

DOC, BUTTON, EDIT, LINK = 50030, 50000, 50004, 50005


class _Rect:
    def __init__(self, b):
        self.left, self.top, self.right, self.bottom = b


class _Arr:
    def __init__(self, items):
        self.items = list(items)
        self.Length = len(self.items)

    def GetElement(self, i):
        return self.items[i]


class _Pattern:
    def __init__(self, el):
        self.el = el

    def QueryInterface(self, _iface):
        return self

    def Invoke(self):
        self.el.invoked += 1


class E:
    """A fake UIA element. `gone`: its properties raise, as a vanished element's do."""

    def __init__(self, ct, name="", aid="", rid="", bounds=(0, 0, 10, 10), off=False, children=(),
                 invokable=True, gone=False):
        self.ct, self.name, self.aid, self.rid = ct, name, aid, rid
        self.bounds, self.off, self.children = bounds, off, list(children)
        self.invokable, self.gone, self.invoked = invokable, gone, 0

    def _p(self, value):
        if self.gone:
            raise OSError("UIA_E_ELEMENTNOTAVAILABLE")
        return value

    # cached and current properties (the same here)
    def __getattr__(self, attr):
        for prefix in ("Cached", "Current"):
            if attr.startswith(prefix):
                key = attr[len(prefix):]
                table = {"ControlType": self.ct, "Name": self.name, "AutomationId": self.aid,
                         "BoundingRectangle": _Rect(self.bounds), "IsOffscreen": self.off,
                         "IsEnabled": True, "HasKeyboardFocus": False, "IsKeyboardFocusable": True,
                         "IsPassword": False, "LocalizedControlType": ""}
                if key in table:
                    return self._p(table[key])
        raise AttributeError(attr)

    def GetRuntimeId(self):
        if not self.rid:
            raise OSError("no runtime id")
        return tuple(int(x) for x in self.rid.split(","))

    def GetCachedPropertyValue(self, pid):
        if pid == 30000:
            return self.GetRuntimeId() if self.rid else None
        return {30019: False, 30045: "", 30028: False}.get(pid, "")

    GetCurrentPropertyValue = GetCachedPropertyValue

    def GetCurrentPattern(self, pid):
        return _Pattern(self) if (pid == 10000 and self.invokable) else None

    def descendants(self):
        for c in self.children:
            yield c
            yield from c.descendants()

    def FindAll(self, _scope, cond):
        return _Arr([d for d in self.descendants() if cond(d)])

    def FindAllBuildCache(self, scope, cond, _request):
        return self.FindAll(scope, cond)


class _Request:
    TreeScope = 0

    def AddProperty(self, _pid):
        pass


class FakeUIA:
    def __init__(self, root):
        self.root = root

    def ElementFromHandle(self, _h):
        return self.root

    def CreateTrueCondition(self):
        return lambda e: True

    def CreatePropertyCondition(self, pid, value):
        def match(e):
            try:
                return {30003: e.ct, 30005: e.name, 30011: e.aid, 30022: e.off}[pid] == value
            except OSError:
                return False
        return match

    def CreateAndCondition(self, a, b):
        return lambda e: a(e) and b(e)

    def CreateCacheRequest(self):
        return _Request()


def _page(*children, nested=()):
    """A window holding the page's document; each `nested` document is ALSO listed as a
    document of its own, the way Chrome lists an iframe's document (measured 2026-11-28)."""
    doc = E(DOC, rid="42,1,1", children=list(children) + list(nested))
    return E(0, rid="42,0", bounds=(0, 0, 1000, 800), children=[doc])


@pytest.fixture
def tree(monkeypatch):
    def use(root):
        monkeypatch.setattr(bridge, "_uia", lambda: FakeUIA(root))
        monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
        monkeypatch.setattr(bridge, "page_census", _REAL_CENSUS)
        monkeypatch.setattr(bridge, "invoke_page_element", _REAL_INVOKE)
        monkeypatch.setattr(bridge, "set_page_element_value", _REAL_SET_VALUE)
        return root
    return use


def _buttons(n, special=None, start_rid=100):
    special = special or {}
    out = []
    for i in range(n):
        name, rid = special.get(i, (f"項目{i}", f"42,2,{start_rid + i}"))
        out.append(E(BUTTON, name=name, aid=f"b{i}", rid=rid, bounds=(10 + i % 40, 10 + i // 40, 20 + i % 40, 18 + i // 40)))
    return out


# ---- C1: one representation ---------------------------------------------------------------
def test_name_is_read_from_name_or_label_and_spaces_are_collapsed():
    assert page_element.name_of({"label": "儲存"}) == "儲存"
    assert page_element.name_of({"name": "", "label": "儲存"}) == "儲存"
    assert page_element.name_of({"name": " 送  出 "}) == "送 出"
    ident = page_element.identity({"role": "Button", "label": "刪除", "runtime_id": "1,2", "bounds": [1, 2, 3, 4]})
    assert ident == page_element.Identity("button", "刪除", "", "1,2", (1, 2, 3, 4))


def test_the_fused_uia_element_carries_name_runtime_id_and_password(monkeypatch):
    from app.browser import browser_accessibility_reader as acc
    from app.browser import perception_hub

    monkeypatch.setattr(acc, "read_page", lambda handle: {"available": True, "elements": [
        {"ref": "page:0:1#3", "role": "edit", "name": "密碼", "runtime_id": "42,9", "password": True,
         "bounds": [0, 0, 10, 10], "visible": True}]})
    out, _ = perception_hub._from_uia("1")
    assert out[0]["name"] == out[0]["label"] == "密碼"
    assert out[0]["runtime_id"] == "42,9" and out[0]["password"] is True


# ---- C3: completeness --------------------------------------------------------------------
def test_a_read_that_stops_at_its_cap_says_so(tree):
    tree(_page(*_buttons(401)))
    r = bridge._read_uia_document_tree("1", max_elements=400)
    assert len(r["elements"]) == 400 and r["complete"] is False and r["stopped_at_cap"] is True


def test_exactly_the_cap_is_complete(tree):
    tree(_page(*_buttons(400)))
    r = bridge._read_uia_document_tree("1", max_elements=400)
    assert len(r["elements"]) == 400 and r["complete"] is True and r["stopped_at_cap"] is False


def test_an_element_that_vanishes_while_read_makes_the_read_incomplete(tree):
    items = _buttons(5)
    items[2].gone = True
    tree(_page(*items))
    r = bridge._read_uia_document_tree("1")
    assert len(r["elements"]) == 4 and r["complete"] is False and r["elements_vanished"] == 1


def test_an_iframe_listed_twice_is_read_once(tree):
    inner = E(BUTTON, name="框內", aid="f1", rid="42,5,2")
    frame_doc = E(DOC, rid="42,5,1", children=[inner])
    # The iframe's document lies inside the page's: a search for documents finds both.
    tree(_page(E(BUTTON, name="頂層", aid="t", rid="42,2,1"), nested=[frame_doc]))
    r = bridge._read_uia_document_tree("1")
    names = [e["name"] for e in r["elements"]]
    assert names.count("框內") == 1 and r["complete"] is True
    assert r["documents_total"] == 2 and r["documents_inside_another"] == 1
    census = bridge.page_census("1", name="框內")
    assert len(census["controls"]) == 1 and census["complete"] is True


def test_refs_name_their_read(monkeypatch):
    from app.browser import browser_accessibility_reader as acc

    monkeypatch.setattr(acc.uia, "page_elements_for_window", lambda h: {
        "available": True, "complete": True, "elements": [{"ref": "page:0:1", "role": "button", "name": "送出"}]})
    r = acc.read_page("1")
    assert r["elements"][0]["ref"] == f"page:0:1#{r['revision']}" and r["complete"] is True


# ---- C4: uniqueness only from the whole page --------------------------------------------
def _read_as(monkeypatch, controls, revision=9):
    browser_tool._LAST_READ.update(all=controls, revision=revision, complete=False)


def _c(ref, name, rid, role="button"):
    return {"ref": ref, "role": role, "name": name, "runtime_id": rid}


def test_one_read_twin_beyond_the_cap_is_refused(monkeypatch, tree):
    special = {100: ("刪除", "42,2,900"), 600: ("刪除", "42,2,901")}
    tree(_page(*_buttons(800, special)))
    monkeypatch.setattr(rr, "_window_we_work_in", lambda: {"window_handle": "1"})
    _read_as(monkeypatch, [_c("page:0:100#9", "刪除", "42,2,900")])
    call, why = browser_tool._find_named({"target_name": "刪除"}, "click")
    assert why == "beyond:2:1" and "target_ref" not in call


def test_which_last_needs_every_one_of_the_name_in_the_read(monkeypatch, tree):
    special = {100: ("刪除", "42,2,900"), 300: ("刪除", "42,2,901"), 600: ("刪除", "42,2,902")}
    tree(_page(*_buttons(800, special)))
    monkeypatch.setattr(rr, "_window_we_work_in", lambda: {"window_handle": "1"})
    _read_as(monkeypatch, [_c("page:0:100#9", "刪除", "42,2,900"), _c("page:0:300#9", "刪除", "42,2,901")])
    _, why = browser_tool._find_named({"target_name": "刪除", "which": "last"}, "click")
    assert why == "beyond:3:2"


def test_an_off_screen_twin_is_counted(monkeypatch, tree):
    a = E(BUTTON, name="刪除", aid="a", rid="42,2,1")
    b = E(BUTTON, name="刪除", aid="b", rid="42,2,2", bounds=(0, 3000, 10, 3010), off=True)
    tree(_page(a, b))
    monkeypatch.setattr(rr, "_window_we_work_in", lambda: {"window_handle": "1"})
    _read_as(monkeypatch, [_c("page:0:0#9", "刪除", "42,2,1")])
    _, why = browser_tool._find_named({"target_name": "刪除"}, "click")
    assert why == "beyond:2:1"


def test_a_truly_unique_control_is_found(monkeypatch, tree):
    tree(_page(*_buttons(800, {100: ("中間", "42,2,900")})))
    monkeypatch.setattr(rr, "_window_we_work_in", lambda: {"window_handle": "1"})
    _read_as(monkeypatch, [_c("page:0:100#9", "中間", "42,2,900")])
    call, why = browser_tool._find_named({"target_name": "中間"}, "click")
    assert why == "" and call["target_ref"] == "page:0:100#9" and call["revision"] == 9


def test_a_page_that_cannot_be_counted_proves_nothing(monkeypatch):
    monkeypatch.setattr(rr, "page_census", lambda name=None: {"available": False, "complete": False})
    _read_as(monkeypatch, [_c("page:0:1#9", "送出", "1")])
    _, why = browser_tool._find_named({"target_name": "送出"}, "click")
    assert why == "unconfirmed"
    kind, msg = browser_tool._named_step_refusal(why, "送出")
    assert kind == "incomplete_read" and "沒有動它" in msg


def test_a_name_missing_from_an_incomplete_read_is_not_called_absent(monkeypatch):
    browser_tool._LAST_READ.update(all=[{"ref": "e1", "role": "button", "name": "其他"}], revision=3, complete=False)
    _, why = browser_tool._find_named({"target_name": "送出"}, "click")
    assert why == "incomplete_not_found"


# ---- C2: refs move only with their control -----------------------------------------------
def _fused(ref, name, top, rid, role="button"):
    return {"source": "uia", "ref": ref, "role": role, "name": name, "label": name,
            "bounds": [10, top, 110, top + 30], "runtime_id": rid, "automation_id": ""}


def _two_reads(monkeypatch, first, second):
    monkeypatch.setitem(rr._SEEN, "controls", {})
    monkeypatch.setitem(rr._SEEN, "complete", {})
    monkeypatch.setitem(rr._OBS, "fused_elements", first)
    monkeypatch.setitem(rr._OBS, "revision", 5)
    monkeypatch.setitem(rr._OBS, "read_complete", True)
    rr._remember_read(5)
    monkeypatch.setitem(rr._OBS, "fused_elements", second)
    monkeypatch.setitem(rr._OBS, "revision", 6)


def test_save_replaced_by_delete_in_the_same_place_is_never_the_same_control(monkeypatch):
    _two_reads(monkeypatch, [_fused("page:0:3#5", "儲存", 100, "42,1,5")],
               [_fused("page:0:3#6", "刪除", 100, "42,1,15")])
    old = {"target_ref": "page:0:3#5", "revision": 5}
    assert rr._carry_ref_forward(old) is old
    assert not rr._ref_still_means(5, "page:0:3#5")


def test_save_replaced_by_delete_without_runtime_ids_is_refused_too(monkeypatch):
    _two_reads(monkeypatch, [_fused("page:0:3", "儲存", 100, "")], [_fused("page:0:3", "刪除", 100, "")])
    old = {"target_ref": "page:0:3", "revision": 5}
    assert rr._carry_ref_forward(old) is old
    assert not rr._ref_still_means(5, "page:0:3")


def test_a_ref_without_revision_is_held_to_the_read_it_names(monkeypatch):
    _two_reads(monkeypatch, [_fused("page:0:3#5", "儲存", 100, "42,1,5")],
               [_fused("page:0:3#6", "刪除", 100, "42,1,15")])
    monkeypatch.setitem(rr._SEEN, "revision", 6)            # the model has seen read 6
    assert rr._revision_of({"target_ref": "page:0:3#5"}) == 5
    res = rr._click_target("1", {"target_ref": "page:0:3#5"})
    assert res["success"] is False and res["error_type"] == "stale_element_ref"


def test_the_same_node_moved_is_followed(monkeypatch):
    _two_reads(monkeypatch, [_fused("page:0:3#5", "保存", 100, "42,1,2")],
               [_fused("page:0:1#6", "保存", 300, "42,1,4"), _fused("page:0:3#6", "保存", 100, "42,1,7"),
                _fused("page:0:9#6", "保存", 500, "42,1,2")])
    moved = rr._carry_ref_forward({"target_ref": "page:0:3#5", "revision": 5})
    assert moved == {"target_ref": "page:0:9#6", "revision": 6}


def test_an_incomplete_read_never_keeps_unnamed_refs(monkeypatch):
    page = [_fused("page:0:3", "", 100, ""), _fused("page:0:4", "送出", 140, "")]
    _two_reads(monkeypatch, page, [dict(e) for e in page])
    monkeypatch.setitem(rr._SEEN["complete"], 5, False)
    assert not rr._ref_still_means(5, "page:0:4")


# ---- C5: the control is found again before it is pressed ---------------------------------
def test_invoke_presses_the_node_the_read_meant(tree):
    a = E(BUTTON, name="保存", aid="a", rid="42,2,1", bounds=(10, 10, 60, 30))
    b = E(BUTTON, name="保存", aid="b", rid="42,2,2", bounds=(10, 40, 60, 60))
    tree(_page(a, b))
    r = bridge.invoke_page_element("1", name="保存", role="button", bounds=[10, 40, 60, 60],
                                   automation_id="a", runtime_id="42,2,1")
    assert r["success"] and a.invoked == 1 and b.invoked == 0


def test_invoke_refuses_a_node_that_is_gone(tree):
    d = E(BUTTON, name="刪除", aid="del", rid="42,2,15", bounds=(10, 10, 60, 30))
    tree(_page(d))
    r = bridge.invoke_page_element("1", name="儲存", role="button", bounds=[10, 10, 60, 30],
                                   automation_id="save", runtime_id="42,2,5")
    assert not r["success"] and d.invoked == 0


def test_invoke_refuses_a_renamed_node(tree):
    d = E(BUTTON, name="刪除", aid="", rid="42,2,5", bounds=(10, 10, 60, 30))
    tree(_page(d))
    r = bridge.invoke_page_element("1", name="儲存", role="button", bounds=[10, 10, 60, 30], runtime_id="42,2,5")
    assert r["error"] == "page_element_changed" and d.invoked == 0


def test_without_runtime_ids_two_at_the_place_are_refused(tree):
    a = E(BUTTON, name="確定", bounds=(10, 10, 60, 30))
    b = E(BUTTON, name="確定", bounds=(11, 10, 61, 30))
    tree(_page(a, b))
    r = bridge.invoke_page_element("1", name="確定", role="button", bounds=[10, 10, 60, 30])
    assert r["error"] == "ambiguous_page_element" and a.invoked == b.invoked == 0


def test_a_control_with_no_invoke_says_where_it_is_now(tree):
    a = E(BUTTON, name="下一步", rid="42,2,1", bounds=(100, 100, 160, 130), invokable=False)
    tree(_page(a))
    r = bridge.invoke_page_element("1", name="下一步", role="button", bounds=[10, 10, 70, 40], runtime_id="42,2,1")
    assert r["error"] == "not_invokable" and r["bounds"] == [100, 100, 160, 130]


def test_a_failed_press_is_never_a_mouse_click_at_the_old_point(monkeypatch):
    from app.browser import existing_browser_executor as uia_exec
    from app.desktop import input_controller

    clicks = []
    monkeypatch.setattr(input_controller, "click_screen", lambda *a, **k: clicks.append(a) or {"success": True})
    monkeypatch.setattr(uia_exec, "focus", lambda *a, **k: {"foreground": True})
    monkeypatch.setattr(uia_exec, "verify_foreground", lambda h: {"window_title": "t"})
    monkeypatch.setattr(rr, "_action_gate_error", lambda *a, **k: None)
    monkeypatch.setattr(rr, "_page_names", lambda h: frozenset())
    for error in ("page_element_not_found", "page_element_changed", "error:COMError", "invoke_backend_unavailable"):
        monkeypatch.setattr(bridge, "invoke_page_element", lambda *a, _e=error, **k: {"success": False, "error": _e})
        res = rr._click_accessibility_candidate(
            "1", {"source": "uia", "ref": "page:0:1#2", "role": "button", "name": "儲存",
                  "bounds": [10, 10, 60, 30], "clickable_point": [35, 20]}, {})
        assert res["success"] is False and res["error_type"] == "stale_element_ref"
    monkeypatch.setattr(bridge, "invoke_page_element", lambda *a, **k: {"success": False, "error": "ambiguous_page_element"})
    res = rr._click_accessibility_candidate(
        "1", {"source": "uia", "ref": "page:0:1#2", "role": "button", "name": "儲存",
              "bounds": [10, 10, 60, 30], "clickable_point": [35, 20]}, {})
    assert res["error_type"] == "ambiguous_element"
    assert clicks == []


def test_a_confirmed_control_with_no_invoke_is_clicked_only_where_it_is_now_and_uncovered(monkeypatch):
    from app.browser import existing_browser_executor as uia_exec
    from app.desktop import input_controller

    clicks = []
    monkeypatch.setattr(input_controller, "click_screen", lambda *a, **k: clicks.append(a) or {"success": True})
    monkeypatch.setattr(uia_exec, "focus", lambda *a, **k: {"foreground": True})
    monkeypatch.setattr(uia_exec, "verify_foreground", lambda h: {"window_title": "t"})
    monkeypatch.setattr(rr, "_action_gate_error", lambda *a, **k: None)
    monkeypatch.setattr(rr, "_page_names", lambda h: frozenset())
    monkeypatch.setattr(rr.time, "sleep", lambda *a: None)
    monkeypatch.setattr(bridge, "invoke_page_element", lambda *a, **k: {
        "success": False, "error": "not_invokable", "bounds": [100, 100, 160, 130], "point": [130, 115]})
    cand = {"source": "uia", "ref": "page:0:1#2", "role": "button", "name": "下一步",
            "bounds": [10, 10, 70, 40], "clickable_point": [40, 25]}
    monkeypatch.setattr(bridge, "what_is_on_top", lambda *a, **k: {"state": "covered", "by": {"name": "廣告"}})
    res = rr._click_accessibility_candidate("1", dict(cand), {})
    assert res["error_type"] == "target_not_reachable" and clicks == []
    monkeypatch.setattr(bridge, "what_is_on_top", lambda *a, **k: {"state": "clear"})
    monkeypatch.setattr("app.browser.visible_click_recovery.recover", lambda *a, **k: {
        "verified": False, "recovered": False, "strategy_used": "", "recovery_attempts": []})
    rr._click_accessibility_candidate("1", dict(cand), {})
    assert clicks and clicks[0][:2] == (130, 115)


def test_a_click_by_ref_needs_a_read_to_belong_to(monkeypatch):
    monkeypatch.setitem(rr._OBS, "fused_elements", [_fused("page:0:3", "送出", 100, "42,1,1")])
    monkeypatch.setitem(rr._SEEN, "revision", None)
    res = rr._click_target("1", {"target_ref": "page:0:3"})
    assert res["error_type"] == "missing_snapshot_revision"


def test_a_field_is_never_matched_by_place_alone():
    want = {"role": "edit", "name": "姓名", "bounds": [10, 10, 110, 30]}
    other = {"role": "edit", "name": "電話", "bounds": [10, 10, 110, 30]}
    assert bridge._descriptor_match_score(other, want) == -1
    unnamed = {"role": "edit", "name": "", "bounds": [10, 10, 110, 30]}
    assert bridge._descriptor_match_score({"role": "edit", "name": "", "bounds": [10, 200, 110, 230]}, unnamed) == -1
    assert bridge._descriptor_match_score(dict(unnamed), unnamed) > 0
    with_id = {"role": "edit", "name": "問題", "runtime_id": "1,2", "bounds": [10, 10, 110, 30]}
    assert bridge._descriptor_match_score({**with_id, "runtime_id": "1,3"}, with_id) == -1
    assert bridge._descriptor_match_score({**with_id, "bounds": [10, 90, 110, 120]}, with_id) == 100


def test_a_value_goes_into_the_field_the_read_meant(tree):
    name_field = E(EDIT, name="姓名", aid="name", rid="42,3,1", bounds=(10, 10, 110, 30))
    phone = E(EDIT, name="電話", aid="phone", rid="42,3,2", bounds=(10, 40, 110, 60))
    tree(_page(name_field, phone))
    r = bridge._set_page_element_value_once(
        "1", {"role": "edit", "name": "姓名", "automation_id": "name", "runtime_id": "42,3,9",
              "bounds": [10, 10, 110, 30]}, "王小明")
    assert r["success"] is False and r["error"] == "editable_target_not_found"


# ---- C5.4: a candidate from another reading is confirmed where it is --------------------
def test_point_check_needs_a_name_and_a_clear_hit_test(monkeypatch):
    from app.browser import point_check

    assert point_check.still_there("1", {"bounds": [0, 0, 10, 10]})["ok"] is False
    monkeypatch.setattr(bridge, "what_is_on_top", lambda *a, **k: {"state": "clear"})
    assert point_check.still_there("1", {"name": "送出", "bounds": [0, 0, 10, 10]})["ok"] is True
    monkeypatch.setattr(bridge, "what_is_on_top", lambda *a, **k: {"state": "covered"})
    assert point_check.still_there("1", {"name": "送出", "bounds": [0, 0, 10, 10]})["ok"] is False


def test_a_publish_button_named_twice_is_not_pressed():
    from app.browser import external_commit_executor as ece
    from app.browser import site_profiles

    class Ops:
        clicked = []

        def observe(self, handle, profile):
            two = [{"candidate_id": f"c{i}", "semantic_type": "commit_action", "label": "發佈", "role": "button",
                    "enabled": True, "bounds": [0, 10 * i, 10, 10 * i + 8], "clickable_point": [5, 10 * i + 4]}
                   for i in range(2)]
            return {"classified": two, "elements": two}

        def click(self, point):
            self.clicked.append(point)

        def session_interactive(self):
            return True

    ops = Ops()
    rec = ece.commit(content="hi", profile=site_profiles.GENERIC, handle="1", commit_authorized=True,
                     live_commit_authorized=True, ops=ops)
    assert rec["reason"] in ("commit_button_ambiguous",) or rec.get("result") != "success"
    assert ops.clicked == []
