"""What the 2026-12-07 live Facebook fill run showed, fixed in the shared browser code.

1. A type-ahead choice 「verified」 by the words typed to search it. runtime_router._select_target
   types the label into a type-ahead first (so the page offers it), then windows_uia_bridge.
   _select_in_page_list_once presses the option and asks whether the field now "holds" the
   label - which it did before the press, because those are the words typed. The select was
   reported verified, the real-click fallback was skipped, and the page held no chosen
   category. Only what changed with the press counts now.
2. A work window left open behind the browser's own 「要離開網站嗎？」 prompt. The prompt is
   answered 「離開」 only for the task's own window and only when the caller names why the
   unsaved input may go (task cancelled / test ended / owner authorized).
3. A second tab opened in the task's own work window: the tab registry did not know work-window
   tabs. In its own work window, with its own tab in front, the page opens in that tab.

Nothing on this computer is opened, read or pressed; Windows' accessibility is stood in.
"""

from __future__ import annotations

import pytest

from app.browser import job_window, runtime_router as rr, task_binding, work_window
from app.browser import windows_uia_bridge as bridge


# 1. a type-ahead's choice is proven only by what changed ----------------------------------------
class _Option:
    def __init__(self, page, name="軟體"):
        self.page, self.CurrentName = page, name

    def GetCurrentPattern(self, pid):
        return self if pid == bridge._INVOKE_PATTERN_ID and self.page["invokable"] else None

    def QueryInterface(self, _iface):
        return self

    def Invoke(self):
        self.page["pressed"] += 1
        if self.page["press_chooses"]:
            self.page["chosen"] = True
            self.page["shown"] = self.page["shown"] or not self.page["typed"]


@pytest.fixture
def page(monkeypatch):
    """A list / type-ahead as the bridge reads it. `typed`: the field's value holds the label
    before anything is pressed (the words typed to search it)."""
    state = {"typed": False, "shown": False, "chosen": False, "press_chooses": False, "click_chooses": False,
             "pressed": 0, "clicked": 0, "invokable": True}
    option = _Option(state)
    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: object())
    monkeypatch.setattr(bridge, "_live_chooser", lambda iuia, h, d: object())
    monkeypatch.setattr(bridge, "interaction_check", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(bridge, "_options_under", lambda iuia, c, label: [option])
    monkeypatch.setattr(bridge, "_options_in_page", lambda iuia, h, label: [option])
    monkeypatch.setattr(bridge, "_runtime_id", lambda o: "r1")
    monkeypatch.setattr(bridge, "_open_chooser", lambda c, h: False)
    monkeypatch.setattr(bridge, "_field_holds", lambda c, label: state["typed"] or (state["chosen"] and False))
    monkeypatch.setattr(bridge, "_list_shows", lambda iuia, h, d, label: state["shown"])
    monkeypatch.setattr(bridge, "_names_mentioning",
                        lambda iuia, h, label: {"移除 " + label} if state["chosen"] else set())

    def click(iuia, o, h, **k):
        state["clicked"] += 1
        if state["click_chooses"]:
            state["chosen"] = True
        return True

    monkeypatch.setattr(bridge, "_click_option", click)
    monkeypatch.setattr("time.sleep", lambda s: None)
    return state


def test_the_typed_search_words_are_not_the_choice(page):
    """The live case: typed, the press chose nothing, the field still holds the typed words."""
    page.update(typed=True)
    r = bridge._select_in_page_list_once("500", {"ref": "page:0:47"}, "軟體")
    assert r["success"] is True and r["verified"] is False          # was True on 2026-12-07
    assert page["pressed"] == 1 and page["clicked"] == 1            # the click fallback is tried now


def test_a_chip_that_appears_after_the_press_proves_the_choice(page):
    page.update(typed=True, press_chooses=True)
    r = bridge._select_in_page_list_once("500", {"ref": "page:0:47"}, "軟體")
    assert r["verified"] is True and r["how"] == "invoke" and page["clicked"] == 0


def test_when_the_press_does_nothing_the_real_click_is_what_chooses(page):
    page.update(typed=True, click_chooses=True)
    r = bridge._select_in_page_list_once("500", {"ref": "page:0:47"}, "軟體")
    assert r["verified"] is True and r["how"] == "mouse" and page["pressed"] == 1 and page["clicked"] == 1


def test_a_plain_list_that_already_shows_it_is_not_pressed_again(page):
    page.update(shown=True)
    r = bridge._select_in_page_list_once("500", {"ref": "page:0:3"}, "軟體")
    assert r == {"success": True, "verified": True, "selected": "軟體", "how": "already_shown"}
    assert page["pressed"] == 0 and page["clicked"] == 0


def test_a_plain_list_pressed_and_then_shown_is_verified_as_before(page):
    page.update(press_chooses=True)
    r = bridge._select_in_page_list_once("500", {"ref": "page:0:3"}, "軟體")
    assert r["verified"] is True and r["how"] == "invoke" and page["clicked"] == 0


def test_a_typed_field_that_also_shows_the_words_is_still_not_taken_as_chosen(page):
    page.update(typed=True, shown=True)
    r = bridge._select_in_page_list_once("500", {"ref": "page:0:47"}, "軟體")
    assert r["how"] != "already_shown" and r["verified"] is False


# 2. the browser's own leave-site prompt -----------------------------------------------------------
class _El:
    def __init__(self, name, ct, parent=None):
        self.CurrentName, self.CurrentControlType, self.parent, self.children = name, ct, parent, []
        self.invoked = 0
        if parent is not None:
            parent.children.append(self)

    def descendants(self):
        for c in self.children:
            yield c
            yield from c.descendants()

    def FindAll(self, _scope, cond):
        return _Found([e for e in self.descendants() if cond is None or e.CurrentControlType == cond[1]])

    def GetCurrentPattern(self, pid):
        return self if pid == bridge._INVOKE_PATTERN_ID else None

    def QueryInterface(self, _iface):
        return self

    def Invoke(self):
        self.invoked += 1


class _Found:
    def __init__(self, items):
        self.items, self.Length = items, len(items)

    def GetElement(self, i):
        return self.items[i]


class _Walker:
    @staticmethod
    def GetParentElement(e):
        return e.parent


class _Uia:
    ControlViewWalker = _Walker()

    def __init__(self, root):
        self.root = root

    def ElementFromHandle(self, _h):
        return self.root

    def CreatePropertyCondition(self, prop, value):
        return (prop, value)

    def CompareElements(self, a, b):
        return a is b


def _window(*, in_page=False, buttons=("離開", "取消"), title="要離開網站嗎？"):
    root = _El("(20+) Facebook - Google Chrome", bridge._WINDOW_CT)
    holder = _El("", bridge._DOCUMENT_CT, root) if in_page else _El("", 50033, root)
    prompt = _El(title, bridge._WINDOW_CT, holder)
    _El(title, 50034, prompt)
    for b in buttons:
        _El(b, bridge._BUTTON_CT, prompt)
    _El("離開", bridge._BUTTON_CT, _El("", bridge._DOCUMENT_CT, root))        # a page's own button
    return root


@pytest.mark.parametrize("root, found, reason", [
    (_window(), True, ""),
    (_window(title="Leave site?", buttons=("Leave", "Cancel")), True, ""),
    (_window(in_page=True), False, "no_prompt"),                         # drawn by the page: not the browser's
    (_window(buttons=("離開", "離開", "取消")), True, "buttons_not_as_expected"),
    (_window(buttons=("離開",)), True, "buttons_not_as_expected"),
    (_window(title="要重新載入網站嗎？", buttons=("重新載入", "取消")), False, "no_prompt"),
])
def test_the_leave_site_prompt_is_the_browsers_own(monkeypatch, root, found, reason):
    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: _Uia(root))
    seen = bridge.leave_site_prompt("143658256")
    assert (seen["found"], seen["reason"], seen["pressed"]) == (found, reason, False)
    pressed = bridge.leave_site_prompt("143658256", press=True)
    leave_buttons = [e for e in root.descendants() if e.CurrentName in ("離開", "Leave")]
    assert pressed["pressed"] is (found and not reason)
    assert sum(e.invoked for e in leave_buttons) == (1 if pressed["pressed"] else 0)


# 2b. who may answer it --------------------------------------------------------------------------
@pytest.fixture
def closing(monkeypatch):
    state = {"gone_after_close": False, "prompt": True, "pressed": 0}
    monkeypatch.setattr(job_window, "_gone", lambda h, t: state["gone_after_close"] or state["pressed"] > 0)
    monkeypatch.setattr("app.runtime.input_gate.cleanup", lambda kind, detail, fn: None)

    def prompt(handle, *, press=False):
        if not state["prompt"]:
            return {"found": False, "pressed": False, "reason": "no_prompt"}
        if press:
            state["pressed"] += 1
        return {"found": True, "pressed": press, "reason": ""}

    monkeypatch.setattr(bridge, "leave_site_prompt", prompt)
    return state


def test_a_window_with_no_prompt_closes_as_before(closing):
    closing.update(gone_after_close=True)
    assert job_window.close_window_reporting("1") == {"closed": True, "reason": ""}


def test_the_prompt_is_not_answered_unless_the_caller_allows(closing):
    out = job_window.close_window_reporting("1")
    assert out == {"closed": False, "reason": "leave_site_prompt", "unsaved_input": True} and closing["pressed"] == 0
    out = job_window.close_window_reporting("1", leave_unsaved=True)
    assert out == {"closed": True, "reason": "", "left_unsaved_input": True} and closing["pressed"] == 1


def test_close_window_keeps_its_answer_and_reports(closing):
    report: dict = {}
    assert job_window.close_window("1", report=report) is False and report["reason"] == "leave_site_prompt"


@pytest.fixture
def own_window(monkeypatch):
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    work_window._WINDOWS["task-a"] = {"handle": "500", "tabs": ["t1", "t2"], "url": "", "site": "facebook.com",
                                     "identity": {}, "opened_at": 0.0, "how": work_window.OPENED_BY_TASK}
    tabs = {"ids": ["t1", "t2"]}
    monkeypatch.setattr(bridge, "tab_items_for_window", lambda h: {"elements": [{"tab_id": t} for t in tabs["ids"]]})
    asked: list = []

    def close(handle, **kw):
        asked.append(kw.get("leave_unsaved"))
        kw.get("report", {}).update({"closed": True, "reason": ""})
        return True

    monkeypatch.setattr(job_window, "close_window", close)
    yield asked, tabs
    work_window.reset_for_tests()
    task_binding.reset_for_tests()


@pytest.mark.parametrize("why, leave", [("", False), ("task_cancelled", True), ("test_ended", True),
                                        ("owner_authorized", True), ("because", False), ("TEST_ENDED", False)])
def test_unsaved_input_goes_only_for_a_named_reason(own_window, why, leave):
    asked, _ = own_window
    out = work_window.close_for_task("task-a", discard_unsaved=why)
    assert out["closed"] is True and asked == [leave]


def test_a_window_holding_a_tab_not_its_own_is_never_closed_whatever_the_reason(own_window):
    asked, tabs = own_window
    tabs["ids"] = ["t1", "someone-elses"]
    out = work_window.close_for_task("task-a", discard_unsaved="test_ended")
    assert out["closed"] is False and out["reason"] == "holds_a_tab_not_ours" and asked == []


# 3. one tab in the task's own work window ------------------------------------------------------
@pytest.fixture
def opening(monkeypatch):
    work_window.reset_for_tests()
    work_window._WINDOWS["task-a"] = {"handle": "500", "tabs": ["t1"], "url": "", "site": "facebook.com",
                                     "identity": {}, "opened_at": 0.0, "how": work_window.OPENED_BY_TASK}
    selected = {"tabs": (["t1"], 1)}
    monkeypatch.setattr(work_window, "_selected_tabs", lambda h: selected["tabs"])
    monkeypatch.setattr(task_binding, "task_key", lambda: "task-a")
    monkeypatch.setattr(rr, "_open_in_own_work_window", lambda *a, **k: None)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "500"})
    monkeypatch.setattr(rr, "_reuse_our_front_tab", lambda h, u: None)
    sent: list = []
    monkeypatch.setattr(rr.uia, "open_url", lambda handle, url, **kw: sent.append(kw) or {
        "success": True, "opened_in": "current_tab" if kw.get("same_tab") else "new_tab"})
    yield sent, selected
    work_window.reset_for_tests()


def test_in_its_own_work_window_the_page_opens_in_its_own_tab(opening):
    sent, _ = opening
    rr._uia_direct("open_url", {"url": "https://www.facebook.com/pages/creation/"})
    assert sent[-1]["same_tab"] is True


@pytest.mark.parametrize("case", ["not_its_window", "front_tab_not_its_own", "asked_for_a_new_tab"])
def test_otherwise_as_before(opening, monkeypatch, case):
    sent, selected = opening
    payload = {"url": "https://www.facebook.com/pages/creation/"}
    if case == "not_its_window":
        monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "999"})
    if case == "front_tab_not_its_own":
        selected["tabs"] = (["someone-elses"], 2)
    if case == "asked_for_a_new_tab":
        payload["new_tab"] = True
    rr._uia_direct("open_url", payload)
    assert sent[-1]["same_tab"] is False
