"""The account named by its own profile's main heading when the title names nobody (2026-12-05).

The zero-Gemini live check opened facebook.com/me in the task's own work tab and read 6
headings (4 usable) - but the window title was not 「名字 | Facebook」, so the account stayed
unknown (`title_has_no_name`). The title is not the only evidence any more: the page /me opened,
in this task's own tab, still on Facebook and not a sign-in / checkpoint page, whose ONE main
heading (level 1, as the browser reports it) is exactly the approved name. Any other heading
with the same words does not count, and two main headings name nobody.

The page is built here the way Chrome reports it through UIA - TEXT elements whose ARIA role is
heading, the level as UIA HeadingLevel or as 「level=N」 in the ARIA properties - and passed
through the real node reader, the real perception mapping and the real page_controls(). Made-up
names only; nothing on this computer is opened or read.
"""

from __future__ import annotations

import pytest

from app.agent import turn_context
from app.browser import browser_accessibility_reader as acc
from app.browser import perception_hub, runtime_router as rr, task_binding, work_window
from app.browser import windows_uia_bridge as bridge
from app.safety import action_authorization as aa
from app.social import identity, pages
from app.tools import social

APPROVED = "王小明"
_PAGE_CONTROLS = rr.page_controls                   # the real ones, kept before any test replaces them
_PAGE_HEADINGS = bridge.page_headings
_HEADING_LEVEL, _ARIA_ROLE, _ARIA_PROPS = 30173, 30101, 30102


class _El:
    """A UIA element as Chrome hands it over (Current* properties, property values by id)."""

    def __init__(self, ct, name, *, aria_role="", level_uia=0, aria_props="", top=0, rid=1, offscreen=False):
        self.CurrentControlType, self.CurrentName = ct, name
        self.CurrentBoundingRectangle = type("R", (), {"left": 10, "top": top, "right": 400, "bottom": top + 30})()
        self.CurrentIsOffscreen, self.CurrentIsEnabled = offscreen, True
        self.CurrentAutomationId, self.CurrentHasKeyboardFocus, self.CurrentIsKeyboardFocusable = "", False, False
        self._props = {_ARIA_ROLE: aria_role, _HEADING_LEVEL: level_uia, _ARIA_PROPS: aria_props}
        self._rid = (42, rid)

    def GetCurrentPropertyValue(self, prop):
        return self._props.get(prop, 0 if prop == _HEADING_LEVEL else "")

    def GetRuntimeId(self):
        return self._rid


def _heading(name, level, *, how="uia", top=0, rid=1, offscreen=False):
    kw = dict(top=top, rid=rid, offscreen=offscreen)
    if how == "uia":
        return _El(50020, name, aria_role="heading", level_uia=80050 + level if level else 80050, **kw)
    if how == "aria":
        return _El(50020, name, aria_role="heading", aria_props=f"level={level}" if level else "", **kw)
    return _El(50020, name, aria_role="heading", **kw)          # no level said


class _Found:
    def __init__(self, items):
        self._items, self.Length = list(items), len(items)

    def GetElement(self, i):
        return self._items[i]


class _Doc:
    """A page document: answers UIA searches by their condition, the way UIA does."""

    def __init__(self, elements, rid=777):
        self.elements, self.rid = elements, rid

    def GetRuntimeId(self):
        return (42, self.rid)

    def FindAll(self, _scope, cond):
        prop, value = cond
        if prop == 30003:
            return _Found([e for e in self.elements if e.CurrentControlType == value])
        return _Found([e for e in self.elements if e.GetCurrentPropertyValue(prop) == value])

    def FindAllBuildCache(self, *a):
        raise OSError("no cache here: read live")


class _Uia:
    def __init__(self, doc):
        self.root = type("Root", (), {"FindAll": lambda _s, _scope, cond: _Found([doc] if cond == (30003, 50030) else [])})()

    def ElementFromHandle(self, _h):
        return self.root

    def CreatePropertyCondition(self, prop, value):
        return (prop, value)

    def CreateTrueCondition(self):
        return (0, None)

    def CreateCacheRequest(self):
        raise OSError("no cache here")


class _Vanished(_El):
    """An element gone while the page was being read."""

    @property
    def CurrentName(self):
        raise OSError("vanished")

    @CurrentName.setter
    def CurrentName(self, _value):
        pass


def _whole_page(monkeypatch, elements, *, available=True, broken=False, route=True):
    """The whole page as the real windows_uia_bridge.page_headings reads it (census + levels)."""
    if broken:
        elements = list(elements) + [_Vanished(50020, "x", aria_role="heading", level_uia=80051, rid=999)]
    monkeypatch.setattr(bridge, "full_tree_available", lambda: available)
    monkeypatch.setattr(bridge, "_uia", lambda: _Uia(_Doc(elements)))
    monkeypatch.setattr(bridge, "page_headings", _PAGE_HEADINGS)
    if route:
        monkeypatch.setattr(rr, "page_headings", lambda: bridge.page_headings("500"))


def _profile_page(*headings):
    """A profile page: its headings plus the page furniture around them (links, buttons)."""
    els = [_El(50005, "Facebook", top=0, rid=900), _El(50005, "你的個人檔案", top=0, rid=901),
           _El(50000, "編輯個人檔案", top=300, rid=902), _El(50005, "首頁", top=0, rid=903),
           _El(50020, "簡介內容一行", top=500, rid=904)]
    return els + list(headings)


def _read_into_page_controls(monkeypatch, elements):
    """The real chain: bridge._node -> perception_hub._from_uia -> runtime_router.page_controls."""
    nodes = [n for n in (bridge._node(e, f"page:0:{i}") for i, e in enumerate(elements)) if n]
    monkeypatch.setattr(acc, "read_page", lambda handle: {"available": True, "elements": nodes})
    fused, _page = perception_hub._from_uia("500")
    assert fused, "the page read was judged not useful"
    monkeypatch.setitem(rr._OBS, "fused_elements", fused)
    return _PAGE_CONTROLS()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    monkeypatch.setattr(aa, "confirmed", lambda p: [{"name": APPROVED, "kind": "person"}])
    yield
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    turn_context.set_owner_text("")


def _own_work_tab(monkeypatch, address="https://www.facebook.com/profile.php?id=1000"):
    work_window._WINDOWS[task_binding.task_key()] = {"handle": "500", "tabs": ["t1"], "how": work_window.OPENED_BY_TASK}
    monkeypatch.setattr(work_window, "_address", lambda handle: address)


def _check(monkeypatch, *headings, title="Facebook", address="https://www.facebook.com/profile.php?id=1000",
           work_tab=True, on_screen=None, whole=True, broken=False):
    """`headings` are the whole page; `on_screen` what the visible read holds (all by default)."""
    if work_tab:
        _own_work_tab(monkeypatch, address)
    _read_into_page_controls(monkeypatch, _profile_page(*(headings if on_screen is None else on_screen)))
    _whole_page(monkeypatch, _profile_page(*headings), available=whole, broken=broken)
    check: dict = {}
    out = social._account_from_own_profile("facebook", {"ok": True, "title": title}, check)
    return out, check


def test_the_heading_level_is_read_as_chrome_reports_it():
    assert bridge._node(_heading(APPROVED, 1, how="uia"), "r")["heading_level"] == 1
    assert bridge._node(_heading(APPROVED, 2, how="aria"), "r")["heading_level"] == 2
    assert "heading_level" not in bridge._node(_heading(APPROVED, 0, how="none"), "r")
    assert bridge._node(_El(50020, "一般文字"), "r")["role"] == "text"


@pytest.mark.parametrize("how", ["uia", "aria"])
def test_with_no_name_in_the_title_the_one_main_heading_names_the_account(monkeypatch, how):
    out, check = _check(monkeypatch, _heading(APPROVED, 1, how=how, top=200, rid=1),
                        _heading("簡介", 2, how=how, top=400, rid=2), _heading("精選", 2, how=how, top=450, rid=3),
                        _heading("陳大華", 3, how=how, top=700, rid=4))
    assert out["status"] == "ok" and check["basis"] == "profile_main_heading"
    assert check["main_headings"] == 1 and check["address_ok"] is True and check["matches_approved"] is True


def test_the_same_name_in_another_heading_is_not_the_account(monkeypatch):
    """A post by someone with the approved name, while the profile's main heading is another person."""
    out, check = _check(monkeypatch, _heading("陳大華", 1, top=200, rid=1), _heading(APPROVED, 3, top=700, rid=2))
    assert out["status"] == "mismatch" and check["reason"] == "different_account"


def test_the_name_only_in_a_lower_heading_confirms_nothing(monkeypatch):
    out, check = _check(monkeypatch, _heading("簡介", 2, top=400, rid=1), _heading(APPROVED, 3, top=700, rid=2))
    assert out["status"] == "unknown" and check["reason"] == "no_single_main_heading"


def test_two_main_headings_name_nobody(monkeypatch):
    out, check = _check(monkeypatch, _heading(APPROVED, 1, top=200, rid=1), _heading("陳大華", 1, top=260, rid=2))
    assert out["status"] == "unknown" and check["reason"] == "no_single_main_heading" and check["main_headings"] == 2


def test_when_the_browser_does_not_say_the_level_nothing_is_guessed(monkeypatch):
    out, check = _check(monkeypatch, _heading(APPROVED, 0, how="none", top=200, rid=1),
                        _heading("簡介", 0, how="none", top=400, rid=2))
    assert out["status"] == "unknown" and check["reason"] == "heading_level_unknown"


@pytest.mark.parametrize("address", ["https://www.facebook.com/login/?next=%2Fme", "https://www.facebook.com/",
                                     "https://www.facebook.com/checkpoint/123", "https://example.com/wang",
                                     "https://www.facebook.com/pages/?category=your_pages", ""])
def test_only_the_page_me_opened_in_its_own_tab_counts(monkeypatch, address):
    out, check = _check(monkeypatch, _heading(APPROVED, 1, top=200, rid=1), address=address)
    assert out["status"] == "unknown" and check["reason"] == "not_the_own_profile_page"


def test_without_the_tasks_own_work_window_nothing_is_confirmed(monkeypatch):
    out, check = _check(monkeypatch, _heading(APPROVED, 1, top=200, rid=1), work_tab=False)
    assert out["status"] == "unknown" and check["reason"] == "not_the_own_profile_page"


def test_a_title_naming_someone_else_is_never_overruled_by_the_heading(monkeypatch):
    out, check = _check(monkeypatch, _heading(APPROVED, 1, top=200, rid=1), title="陳大華 | Facebook")
    assert out["status"] == "unknown" and check["reason"] == "heading_differs_from_title"


def test_title_and_heading_still_confirm_as_before(monkeypatch):
    out, check = _check(monkeypatch, _heading(APPROVED, 1, top=200, rid=1), title=f"(2) {APPROVED} | Facebook")
    assert out["status"] == "ok" and check["basis"] == "title_and_heading"


def test_two_confirmed_accounts_stay_ambiguous(monkeypatch):
    monkeypatch.setattr(aa, "confirmed", lambda p: [{"name": APPROVED, "kind": "person"},
                                                    {"name": "李大同", "kind": "person"}])
    out, check = _check(monkeypatch, _heading(APPROVED, 1, top=200, rid=1))
    assert out["status"] == "several_confirmed"


def test_no_name_is_kept_in_the_check(monkeypatch):
    import json

    _out, check = _check(monkeypatch, _heading(APPROVED, 1, top=200, rid=1))
    assert APPROVED not in json.dumps(check, ensure_ascii=False)
    assert set(check) <= set(social._CHECK_KEYS)


def test_through_the_tool_a_confirmed_main_heading_lets_the_turn_go_on(monkeypatch):
    """social_accounts itself, its turn verdict and the Page-making gate."""
    from app.agent import safety

    turn_context.set_owner_text("自己打開我已經登入的 Facebook，確認帳號後打開建立粉絲專頁的表單，名稱填「測試小店」")
    _own_work_tab(monkeypatch)
    state = {"at": ""}

    def open_and_read(url, **kw):
        state["at"] = url
        return {"ok": True, "text": "你管理的粉絲專頁", "controls": [], "title": "Facebook"}

    monkeypatch.setattr(pages, "open_and_read", open_and_read)
    monkeypatch.setattr(pages, "read_here", lambda **kw: open_and_read(state["at"]))
    monkeypatch.setattr(social, "PAGE_SETTLE_S", 0.0)
    monkeypatch.setattr(identity, "remember_pages", lambda p, names, *a, **k: list(names))
    profile = _profile_page(_heading(APPROVED, 1, top=200, rid=1), _heading("簡介", 2, top=400, rid=2))
    pages_list = [_El(50020, "你管理的粉絲專頁", aria_role="heading", level_uia=80051, rid=10),
                  _El(50005, "你的個人檔案", rid=11), _El(50005, "首頁", rid=12), _El(50005, "通知", rid=13),
                  _El(50000, "建立粉絲專頁", rid=14)]
    def controls():
        return _read_into_page_controls(monkeypatch, profile if state["at"].endswith("/me") else pages_list)

    def headings():
        _whole_page(monkeypatch, profile if state["at"].endswith("/me") else pages_list, route=False)
        return bridge.page_headings("500")

    monkeypatch.setattr(rr, "page_controls", controls)
    monkeypatch.setattr(rr, "page_headings", headings)
    assert safety.evaluate("browser_type", {"target_ref": "p", "text": "測試小店"})["reason"] == "account_not_verified"
    out = social._accounts({"platform": "facebook"})
    assert out.data["account"]["status"] == "ok"
    assert out.data["account"]["check"]["basis"] == "profile_main_heading"
    assert turn_context.account_check("facebook") == "ok"
    assert safety.evaluate("browser_type", {"target_ref": "p", "text": "測試小店"}).get("reason") != "account_not_verified"


# ── the whole page, not only what is on screen (2026-12-05) ──────────────────────────────────
def test_the_main_heading_below_the_visible_area_is_found_in_the_whole_page(monkeypatch):
    """The live check read 1 heading: what was on screen. The name below the fold still counts."""
    below = _heading(APPROVED, 1, top=1400, rid=1, offscreen=True)
    section = _heading("簡介", 2, top=300, rid=2)
    out, check = _check(monkeypatch, below, section, on_screen=(section,))
    assert out["status"] == "ok" and check["basis"] == "profile_main_heading"
    assert check["headings_source"] == "whole_page" and check["headings_offscreen"] == 1


def test_a_second_main_heading_off_screen_still_makes_it_ambiguous(monkeypatch):
    seen = _heading(APPROVED, 1, top=200, rid=1)
    out, check = _check(monkeypatch, seen, _heading("陳大華", 1, top=3000, rid=2, offscreen=True), on_screen=(seen,))
    assert out["status"] == "unknown" and check["reason"] == "no_single_main_heading"


@pytest.mark.parametrize("kw", [dict(whole=False), dict(broken=True)])
def test_without_a_whole_read_of_the_page_no_only_main_heading_is_concluded(monkeypatch, kw):
    """What is on screen cannot say there is only one: the rest of the page was not read."""
    out, check = _check(monkeypatch, _heading(APPROVED, 1, top=200, rid=1), **kw)
    assert out["status"] == "unknown" and check["reason"] == "page_not_read_whole"
    assert check["headings_source"] == "on_screen"


def test_only_elements_whose_aria_role_is_heading_are_asked_for(monkeypatch):
    _whole_page(monkeypatch, _profile_page(_heading(APPROVED, 1, rid=1)) + [_El(50020, APPROVED, rid=2)])
    got = bridge.page_headings("500")
    assert got["complete"] and [h["name"] for h in got["headings"]] == [APPROVED]
    assert got["headings"][0]["level"] == 1
