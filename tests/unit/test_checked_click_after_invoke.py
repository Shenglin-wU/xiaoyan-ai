"""The general checked click (2026-12-07, Phase 1): a press through accessibility (UIA Invoke)
that a page accepts and ignores is followed by ONE checked real click - only for controls that
can safely be pressed twice, only once the Invoke is shown to have done nothing, and the way
that worked is kept per site and kind of control (never a point) and used first next time.

An isolated stand-in page: no browser, no window, no mouse. The real click path of
runtime_router and the real press_ways store run; Windows' answers are the page's."""

from __future__ import annotations

import pytest

from app.agent import work_notes
from app.browser import existing_browser_executor as uia_exec
from app.browser import press_ways
from app.browser import runtime_router as rr
from app.browser import windows_uia_bridge as bridge

HANDLE = "500"
SITE = "https://www.example-forms.test/pages/new"


class Page:
    """What the page does with each way of pressing: 'nothing', 'page' (its words change),
    'state' (the control reports itself chosen), 'late' (the page changes on the look after
    the press - a slow load), and whether the real click is refused (covered / moving)."""

    def __init__(self, *, on_invoke="nothing", on_click="state", refuse_click="", gone_after_invoke=False):
        self.on_invoke, self.on_click, self.refuse_click = on_invoke, on_click, refuse_click
        self.gone_after_invoke = gone_after_invoke
        self.names = frozenset({("text", "搜尋類別"), ("listitem", "選項甲")})
        self.selected = False
        self.invoked = self.clicked = 0
        self.reads = 0
        self.late_at = None
        self.gone = False

    def page_names(self):
        self.reads += 1
        if self.late_at is not None and self.reads >= self.late_at:
            self.names = self.names | {("text", "已新增選項甲")}
            self.late_at = None
        return self.names

    def invoke(self, *a, **k):
        self.invoked += 1
        if self.on_invoke == "page":
            self.names = self.names | {("text", "已新增選項甲")}
        elif self.on_invoke == "state":
            self.selected = True
        elif self.on_invoke == "late":
            self.late_at = self.reads + 3          # shows a few looks later
        if self.gone_after_invoke:
            self.gone = True
        return {"success": True, "invoked": True}

    def state(self, *a, **k):
        if self.gone:
            return {"ok": False, "error": "page_element_not_found"}
        return {"ok": True, "state": {"selected": self.selected}, "container": "list", "bounds": [10, 10, 90, 30]}

    def real_click(self, *a, **k):
        if self.refuse_click:
            return {"success": False, "how": "mouse", "why": self.refuse_click, "error": "real_click_refused"}
        self.clicked += 1
        if self.on_click == "state":
            self.selected = True
        elif self.on_click == "page":
            self.names = self.names | {("text", "已新增選項甲")}
        return {"success": True, "how": "mouse", "why": "clicked"}


@pytest.fixture
def page(monkeypatch, tmp_path):
    holder = {"page": Page()}
    monkeypatch.setattr(press_ways, "_file", lambda: tmp_path / "press_ways.json")
    monkeypatch.setattr(rr.time, "sleep", lambda s: None)
    monkeypatch.setattr(uia_exec, "focus", lambda h: {"foreground": True})
    monkeypatch.setattr(uia_exec, "verify_foreground", lambda h: {"window_title": "建立 - Chrome"})
    monkeypatch.setattr(rr, "_action_gate_error", lambda *a, **k: None)
    monkeypatch.setattr(rr, "_page_view", lambda h: None)
    monkeypatch.setattr(rr, "_page_names", lambda h: holder["page"].page_names())
    monkeypatch.setattr(rr, "_added_words", lambda a, b: [])
    monkeypatch.setattr(rr, "_attributed", lambda *a, **k: {
        "matches": [], "failures": [], "loose_failures": [], "views_available": False, "scope": "none"})
    monkeypatch.setattr(rr, "_window_dpi", lambda h: 144)
    monkeypatch.setattr(bridge, "invoke_page_element", lambda *a, **k: holder["page"].invoke())
    monkeypatch.setattr(bridge, "page_element_state", lambda *a, **k: holder["page"].state())
    monkeypatch.setattr(bridge, "real_click_page_element", lambda *a, **k: holder["page"].real_click())
    monkeypatch.setattr(bridge, "address_bar_url", lambda h: {"url": SITE})
    return holder


def _cand(role="listitem", name="選項甲"):
    return {"source": "uia", "ref": "page:0:7", "role": role, "name": name,
            "bounds": [10, 10, 90, 30], "clickable_point": [50, 20], "runtime_id": "42.7"}


def _press(holder, page, cand=None, payload=None):
    holder["page"] = page
    return rr._click_accessibility_candidate(HANDLE, cand or _cand(), payload or {})


def _key(role="listitem"):
    return press_ways.key_for("example-forms.test", role, "list")


# ---- 1 + 2: Invoke ignored, the checked real click takes effect, and the effect is READ back ----
def test_an_invoke_the_page_ignores_is_followed_by_one_checked_real_click(page):
    p = Page(on_invoke="nothing", on_click="state")
    r = _press(page, p)
    assert p.invoked == 1 and p.clicked == 1
    assert r["outcome"]["path"] == "mouse_after_invoke" and r["page_changed"] is True
    assert r["verification_evidence"][0] == "real_click_after_invoke"
    assert "control_state_changed" in r["verification_evidence"]          # read back, not 「clicked」
    assert r["second_way"]["after_invoke"] == {"clicked": True, "changed": True, "why": "control_state_changed"}


def test_a_click_reported_sent_that_changed_nothing_is_not_called_done(page):
    p = Page(on_invoke="nothing", on_click="nothing")
    r = _press(page, p)
    assert p.clicked == 1 and r["page_changed"] is False and r["verified"] is False
    assert r["second_way"]["after_invoke"]["changed"] is False


def test_an_invoke_that_works_is_not_followed_by_anything(page):
    for effect in ("page", "state"):
        p = Page(on_invoke=effect)
        r = _press(page, p)
        assert p.clicked == 0 and r["outcome"]["path"] == "uia_invoke" and r["page_changed"] is True


# ---- 5 (Phase-1 item 5): a slow page is waited out, never pressed over ----
def test_a_late_effect_of_the_invoke_is_never_clicked_over(page):
    p = Page(on_invoke="late")
    r = _press(page, p)
    assert p.clicked == 0 and r["page_changed"] is True and r["outcome"]["path"] == "uia_invoke"


def test_a_control_gone_after_the_invoke_is_not_clicked(page):
    p = Page(on_invoke="nothing", gone_after_invoke=True)
    r = _press(page, p)
    assert p.clicked == 0 and r["second_way"]["after_invoke"]["refused"] == "control_not_found_again"


# ---- 3: the way that worked is reused, with every check still run ----
def test_after_two_ignored_invokes_the_real_click_comes_first(page):
    for _ in range(2):
        _press(page, Page(on_invoke="nothing", on_click="state"))
    assert press_ways.prefers_real_click(_key())
    p = Page(on_invoke="nothing", on_click="state")
    r = _press(page, p)
    assert p.invoked == 0 and p.clicked == 1                               # no seconds lost on Invoke
    assert r["outcome"]["path"] == "mouse_known_way" and r["page_changed"] is True
    assert r["verification_evidence"][0] == "real_click_known_way"


def test_a_known_way_refused_by_its_checks_leaves_the_ordinary_press(page):
    for _ in range(2):
        _press(page, Page(on_invoke="nothing", on_click="state"))
    p = Page(on_invoke="state", refuse_click="option_moving")
    r = _press(page, p)
    assert p.invoked == 1 and r["outcome"]["path"] == "uia_invoke"
    assert r["second_way"]["known_way"] == {"success": False, "why": "option_moving", "error": "real_click_refused"}


def test_one_success_is_not_yet_a_habit(page):
    _press(page, Page(on_invoke="nothing", on_click="state"))
    assert not press_ways.prefers_real_click(_key())


# ---- 5: moving or covered controls are refused, and nothing else is tried ----
@pytest.mark.parametrize("why", ["option_moving", "option_covered:button", "option_unknown:other_window_on_top",
                                 "option_offscreen", "option_name_not_exact", "click_point_covered_by_other_window"])
def test_a_refused_real_click_clicks_nothing_and_teaches_nothing(page, why):
    p = Page(on_invoke="nothing", refuse_click=why)
    r = _press(page, p)
    assert p.clicked == 0 and r["page_changed"] is False
    assert r["second_way"]["after_invoke"]["refused"] == why
    assert press_ways.listing() == []                                      # 7: no record from a refusal


# ---- 6: what has side effects is never pressed a second way ----
@pytest.mark.parametrize("role,name", [
    ("button", "下一步"), ("button", "發佈"), ("checkbox", "同意條款"), ("link", "前往付款"),
    ("listitem", "刪除"), ("listitem", "發佈貼文"), ("listitem", "送出"), ("menuitem", "付款"),
    ("menuitem", "刪除貼文"), ("option", "確認購買"), ("listitem", "建立粉絲專頁"), ("menuitem", "Delete"),
    ("menuitem", "Submit"), ("radio", "Pay now"), ("listitem", ""),
])
def test_controls_with_side_effects_get_no_second_press(page, role, name):
    p = Page(on_invoke="nothing", on_click="state")
    r = _press(page, p, _cand(role, name))
    assert p.clicked == 0 and "second_way" not in r and r["page_changed"] is False
    assert press_ways.listing() == []


def test_an_outward_press_gets_no_second_press(page):
    p = Page(on_invoke="nothing", on_click="state")
    _press(page, p, payload={"outward": True})
    assert p.clicked == 0


def test_the_decision_is_per_control_not_per_site():
    assert rr._why_not_click_again(_cand("listitem", "選項甲"), {}) == ""
    assert rr._why_not_click_again(_cand("listitem", "刪除這一列"), {}) == "risky_name"
    assert rr._why_not_click_again(_cand("button", "選項甲"), {}) == "not_a_control_safe_to_press_twice"
    assert rr._why_not_click_again(_cand("checkbox", "選項甲"), {}) == "not_a_control_safe_to_press_twice"


# ---- 7: failures never turn into a learned way ----
def test_two_clicks_that_did_nothing_end_the_preference(page):
    for _ in range(2):
        _press(page, Page(on_invoke="nothing", on_click="state"))
    assert press_ways.prefers_real_click(_key())
    for _ in range(2):
        _press(page, Page(on_invoke="nothing", on_click="nothing"))
    assert not press_ways.prefers_real_click(_key())


def test_an_invoke_seen_working_again_ends_the_preference(page):
    for _ in range(2):
        _press(page, Page(on_invoke="nothing", on_click="state"))
    press_ways.note(_key(), press_ways.INVOKE_OK, now=__import__("time").time() + 5)
    assert not press_ways.prefers_real_click(_key())


def test_what_is_kept_has_no_point_name_or_page_words(page, tmp_path):
    for _ in range(2):
        _press(page, Page(on_invoke="nothing", on_click="state"))
    kept = (tmp_path / "press_ways.json").read_text(encoding="utf-8")
    assert "選項甲" not in kept and "[50" not in kept and "已新增" not in kept and "clickable" not in kept
    assert list(__import__("json").loads(kept)) == ["example-forms.test|listitem|list"]


def test_the_store_refuses_what_it_is_not_for(tmp_path, monkeypatch):
    monkeypatch.setattr(press_ways, "_file", lambda: tmp_path / "p.json")
    assert press_ways.key_for("site.test", "button") == ""
    assert press_ways.key_for("", "listitem") == ""
    assert press_ways.note("site.test|listitem|", "clicked_somewhere") is False
    k = press_ways.key_for("site.test", "listitem")
    t0 = 1_000_000.0
    for i in range(2):
        press_ways.note(k, press_ways.INVOKE_IGNORED, now=t0 + i)
        press_ways.note(k, press_ways.MOUSE_OK, now=t0 + i)
    assert press_ways.prefers_real_click(k, now=t0 + 10)
    assert not press_ways.prefers_real_click(k, now=t0 + press_ways.KEEP_DAYS * 86400 + 100)   # gone stale
    assert press_ways.forget("site.test") == 1 and press_ways.listing() == []


# ---- 4: any screen - resolution, DPI, zoom, a monitor left of the main one ----
class _Opt:
    def __init__(self, box, name="選項甲"):
        self.CurrentName, self.CurrentIsOffscreen, self.CurrentIsEnabled = name, False, True
        self.boxes = [box]


@pytest.mark.parametrize("box", [
    [10, 10, 90, 30],                    # 100 %
    [15, 15, 135, 45],                   # 150 % DPI / zoom: the same control, its own box
    [20, 20, 180, 60],                   # 200 %
    [-1688, 300, -1500, 340],            # a monitor to the left of the main one
    [-1600, -900, -1400, -860],          # above and to the left
])
def test_the_checked_click_goes_where_the_control_is_now_on_any_screen(monkeypatch, box):
    clicks = []
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setattr(bridge, "_option_box", lambda iuia, o: (o.boxes[0], True))
    mid = [(box[0] + box[2]) // 2, (box[1] + box[3]) // 2]
    monkeypatch.setattr(bridge, "what_is_on_top", lambda h, b, n="", **k: {"state": "clear", "point": mid})
    from app.desktop import input_controller

    monkeypatch.setattr(input_controller, "click_screen",
                        lambda x, y, *, expect_window=None: clicks.append((x, y)) or {"success": True})
    why: list = []
    assert bridge._click_option(object(), _Opt(box), HANDLE, label="選項甲", why=why) is True
    (x, y), = clicks
    assert box[0] <= x <= box[2] and box[1] <= y <= box[3] and why == ["clicked"]


def test_a_box_that_shifts_by_a_scaling_step_is_moving_not_the_same():
    assert bridge.click_option_problem(name="選項甲", label="選項甲", offscreen=False, enabled=True,
                                       box=[10, 10, 90, 30], box_again=[15, 15, 135, 45]) == "option_moving"


# ---- work notes keep the way, never the point ----
class _R:
    def __init__(self, path):
        self.success, self.error_type = True, ""
        self.data = {"outcome": {"state": "state_changed_unconfirmed", "path": path}}


def test_a_work_note_says_which_way_took_effect():
    ctx: dict = {}
    work_notes.note_call(ctx, "browser_click", {"target_ref": "page:0:7"}, _R("mouse_after_invoke"))
    work_notes.note_call(ctx, "browser_click", {"target_ref": "page:0:8"}, _R("uia_invoke"))
    log = ctx["_work_log"]
    assert [e.get("how") for e in log] == ["mouse_after_invoke", "uia_invoke"]
    steps, _ = work_notes._outline(log)
    assert steps[0].endswith(work_notes._REAL_CLICK_NOTE) and not steps[-1].endswith(work_notes._REAL_CLICK_NOTE)
