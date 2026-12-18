"""P0e: a minimised browser window, or one not on the desktop, is never a candidate (criteria
docs/Xiaoyan_Browser_P0e_Criteria_20261201.md, cases C1-C18).

From the first reading of a real desktop (record 11f3101b): three of eight Chrome windows
were minimised, all of them candidates, two of them above visible windows in the order.

Offline: the windows, where they are and what is in front are this file's own. Nothing here
reads a real window.
"""

from __future__ import annotations

import ctypes
import importlib.util
import itertools
import logging
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agent import safety
from app.browser import runtime_router as rr
from app.browser import task_binding, window_choice, window_identity
from app.desktop.drivers import windows_uia
from app.safety import action_authorization as aa
from tests.unit.test_browser_p0c_criteria import launches  # noqa: F401 - a fixture
from tests.unit.test_browser_p0d_criteria import NOTEPAD, OWN, screen  # noqa: F401 - `screen` is a fixture
from tests.unit.test_browser_target_binding_p0 import (  # noqa: F401 - `desk` is a fixture
    CHROME, as_task, desk, find_button, press)

ROOT = Path(__file__).resolve().parents[2]
ON, MIN, HID, UNK = window_choice.ON_DESKTOP, window_choice.MINIMIZED, window_choice.HIDDEN, window_choice.UNKNOWN


class Where:
    """Where each window is. Every window is on the desktop until a test says otherwise;
    "error" makes the read itself fail."""

    def __init__(self, monkeypatch):
        self.of: dict[str, str] = {}
        monkeypatch.setattr(window_choice, "PRESENCE", SimpleNamespace(read=self._read))

    def _read(self, window) -> str:
        found = self.of.get(str((window or {}).get("window_handle")), ON)
        if found == "error":
            raise OSError("the state of this window cannot be read")
        return found


@pytest.fixture
def where(monkeypatch):
    return Where(monkeypatch)


@pytest.fixture
def touched(desk, monkeypatch):
    """Every window something tried to restore, maximise or bring forward."""
    seen: list[str] = []
    monkeypatch.setattr(rr, "_maximize_normal_window", lambda h: seen.append(str(h)) or {})
    monkeypatch.setattr(rr.uia, "focus", lambda h, **k: seen.append(str(h)) or {"foreground": True})
    return seen


def three(desk) -> None:
    desk.add("101", pid=11, title="甲 - Google Chrome")
    desk.add("202", pid=22, created=2000, title="乙 - Google Chrome")
    desk.add("303", pid=33, created=3000, title="丙 - Google Chrome")


def two(desk) -> None:
    desk.add("101", pid=11, title="甲 - Google Chrome")
    desk.add("202", pid=22, created=2000, title="乙 - Google Chrome")


def bound(task: str) -> str:
    b = task_binding.get(task)
    return b.identity.hwnd if b is not None else ""


def read() -> dict:
    return rr.execute("snapshot", {})


def nothing_done(desk, task, touched, launches) -> bool:
    return (task_binding.get(task) is None and desk.current == "" and desk.clicks == []
            and touched == [] and launches == [])


# ---- C1-C3, C7: a window that is put away is passed over, wherever it stands ------------------
def test_C1_a_minimised_window_first_in_the_order_is_not_the_one_behind_the_panel(desk, screen, where, touched):
    two(desk)
    where.of["101"] = MIN
    screen.show("101", "202", front=OWN)
    task = as_task("e-c1")
    assert read()["success"] and bound(task) == "202" and desk.current == "202"
    assert "101" not in touched, "the minimised window was restored or brought forward"
    assert window_choice.decide()["how"] == "behind_own"


def test_C2_the_first_window_on_the_desktop_is_taken_not_the_last(desk, screen, where):
    three(desk)
    where.of["101"] = MIN
    screen.show("101", "202", "303", front=OWN)
    task = as_task("e-c2")
    assert read()["success"] and bound(task) == "202"


def test_C3_the_window_in_front_is_chosen_with_a_minimised_one_beside_it(desk, screen, where):
    two(desk)
    where.of["101"] = MIN
    screen.show("101", "202", front="202")
    task = as_task("e-c3")
    assert read()["success"] and bound(task) == "202"
    assert window_choice.decide()["how"] == "foreground"


def test_C7_a_window_on_another_virtual_desktop_is_passed_over(desk, screen, where):
    two(desk)
    where.of["101"] = HID
    screen.show("101", "202", front=OWN)
    task = as_task("e-c7")
    assert read()["success"] and bound(task) == "202"


@pytest.mark.parametrize("order", list(itertools.permutations(["101", "202", "303"])))
@pytest.mark.parametrize("put_away", [MIN, HID])
def test_a_window_put_away_is_never_chosen_whatever_its_place_in_the_order(desk, screen, where, order, put_away):
    three(desk)
    where.of["101"] = put_away
    screen.show(*order, front=OWN)
    task = as_task("e-any-order")
    assert read()["success"]
    assert bound(task) == next(h for h in order if h != "101"), "the first window ON THE DESKTOP, from the front"


# ---- C4: one window left over is not 「the only one」 ----------------------------------------
@pytest.mark.parametrize("front", [NOTEPAD, None])
@pytest.mark.parametrize("put_away", [MIN, HID, UNK])
def test_C4_the_one_window_left_over_is_not_chosen_silently(desk, screen, where, touched, launches, front, put_away):
    two(desk)
    where.of["101"] = put_away
    screen.show("101", "202", front=front)
    task = as_task("e-c4")
    out = read()
    assert not out["success"] and out["error_type"] == "browser_window_ambiguous"
    assert "2 個瀏覽器視窗" in out["error_message"] and "點到最前面" in out["error_message"]
    assert nothing_done(desk, task, touched, launches)


# ---- C5, C6: browser windows open and none usable ------------------------------------------
def test_C5_the_only_window_minimised_is_not_chosen_restored_or_replaced(desk, screen, where, touched, launches):
    desk.add("101", pid=11)
    where.of["101"] = MIN
    screen.show("101", front=NOTEPAD)
    task = as_task("e-c5", "打開 YouTube")
    out = read()
    assert not out["success"] and out["error_type"] == window_choice.NOT_ON_DESKTOP
    assert "縮小在工作列" in out["error_message"] and "沒有另外開" in out["error_message"]
    assert nothing_done(desk, task, touched, launches)
    # every kind of call says the same, and none of them touches a window or starts a browser
    for action, payload in (("open_url", {"url": "https://example.org/"}), ("read_page", {}),
                            ("find_primary_commit_action", {}), ("press_key", {"key": "Enter"})):
        again = rr.execute(action, payload)
        assert not again["success"] and again["error_type"] in (
            window_choice.NOT_ON_DESKTOP, "normal_browser_takeover_unavailable"), (action, again)
    assert nothing_done(desk, task, touched, launches)


@pytest.mark.parametrize("front", [OWN, NOTEPAD, "101", None])
def test_C6_every_window_minimised_nothing_is_chosen(desk, screen, where, touched, launches, front):
    two(desk)
    where.of.update({"101": MIN, "202": MIN})
    screen.show("101", "202", front=front)
    task = as_task("e-c6")
    out = read()
    assert not out["success"] and out["error_type"] == window_choice.NOT_ON_DESKTOP
    assert "2 個" in out["error_message"]
    assert nothing_done(desk, task, touched, launches)


# ---- C8-C11: what cannot be read is not chosen, and nothing behind it is taken --------------
@pytest.mark.parametrize("unreadable", [UNK, "error", "something else"])
def test_C8_an_unreadable_window_in_the_way_stops_the_search(desk, screen, where, touched, launches, unreadable):
    two(desk)
    where.of["101"] = unreadable
    screen.show("101", "202", front=OWN)
    task = as_task("e-c8")
    out = read()
    assert not out["success"] and out["error_type"] == window_choice.UNVERIFIABLE
    assert "確認不了" in out["error_message"]
    assert nothing_done(desk, task, touched, launches)


def test_C9_an_unreadable_window_behind_the_first_usable_one_does_not_matter(desk, screen, where):
    two(desk)
    where.of["202"] = UNK
    screen.show("101", "202", front=OWN)
    task = as_task("e-c9")
    assert read()["success"] and bound(task) == "101"


def test_C10_the_window_in_front_is_chosen_with_an_unreadable_one_beside_it(desk, screen, where):
    two(desk)
    where.of["101"] = UNK
    screen.show("101", "202", front="202")
    task = as_task("e-c10")
    assert read()["success"] and bound(task) == "202"


@pytest.mark.parametrize("front", [OWN, NOTEPAD, "101", None])
def test_C11_the_only_window_unreadable_is_not_chosen(desk, screen, where, touched, launches, front):
    desk.add("101", pid=11)
    where.of["101"] = UNK
    screen.show("101", front=front)
    task = as_task("e-c11")
    out = read()
    assert not out["success"] and out["error_type"] == window_choice.UNVERIFIABLE
    assert nothing_done(desk, task, touched, launches)


def test_a_minimised_window_between_is_passed_over_but_an_unreadable_one_is_not(desk, screen, where):
    three(desk)
    where.of.update({"101": MIN, "202": UNK})
    screen.show("101", "202", "303", front=OWN)
    made = window_choice.decide()
    assert made["window"] is None and made["how"] == "unverifiable"
    assert made["set_aside"] == {MIN: 1, HID: 0, UNK: 1} and made["on_desktop"] == 1 and made["count"] == 3


# ---- C12: the system names a minimised window as the one in front ---------------------------
def test_C12_a_foreground_window_that_is_minimised_is_not_chosen(desk, screen, where, touched, launches):
    two(desk)
    where.of["101"] = MIN
    screen.show("101", "202", front="101")
    task = as_task("e-c12")
    out = read()
    assert not out["success"] and out["error_type"] == "browser_window_ambiguous"
    assert nothing_done(desk, task, touched, launches)


# ---- C13, C14: what P0d did stays -----------------------------------------------------------
@pytest.mark.parametrize("front", [OWN, NOTEPAD, "101", None])
def test_C13_the_only_window_on_the_desktop_is_chosen_as_before(desk, screen, where, front):
    desk.add("101", pid=11)
    screen.show("101", front=front)
    task = as_task("e-c13")
    assert read()["success"] and bound(task) == "101"
    assert window_choice.choose() == {"window": window_choice.candidates()[0], "how": "only", "count": 1}


def test_C14_with_no_browser_window_at_all_one_is_still_started(desk, screen, where, launches, monkeypatch):
    from app.browser import system_browser_discovery as disc

    monkeypatch.setattr(disc, "discover_all", lambda: {"default_browser": "chrome", "installed": [
        {"browser": "chrome", "executable_path": r"C:\Program Files\Google\Chrome\Application\chrome.exe"}]})
    screen.show(front=NOTEPAD)
    as_task("e-c14", "打開 YouTube")
    out = rr._ensure_normal_window()                                                   # noqa: SLF001
    assert len(launches) == 1 and out["reason"].startswith("launch_failed")


# ---- C15: a task that has its window keeps it (E6) ------------------------------------------
def test_C15_a_bound_task_keeps_its_window_when_it_is_minimised(desk, screen, where, launches):
    two(desk)
    screen.show("101", "202")
    task = as_task("e-c15")
    assert read()["success"] and bound(task) == "101"
    where.of["101"] = MIN
    for front in ("202", OWN, NOTEPAD, None):
        screen.show("202", "101", front=front)
        desk.current = ""
        assert read()["success"] and bound(task) == "101" and desk.current == "101", f"moved to another window ({front})"
    assert launches == []


def test_C15_a_task_that_lost_a_window_does_not_get_the_one_left_on_the_desktop(desk, screen, where, launches):
    """The bound window is CLOSED; of the two left one is minimised. The harmless task is told
    once (P0 A1); what it gets next is chosen by the rules - never 「the one left over」."""
    three(desk)
    screen.show("101", "202", "303")
    task = as_task("e-c15-lost")
    assert read()["success"] and bound(task) == "101"
    del desk.windows["101"]
    where.of["202"] = MIN
    screen.show("202", "303", front=NOTEPAD)
    assert read()["error_type"] == "bound_window_lost"
    out = read()
    assert not out["success"] and out["error_type"] == "browser_window_ambiguous"
    assert task_binding.get(task) is None and launches == []


# ---- C16: same titles (E7) ------------------------------------------------------------------
def alike(desk) -> None:
    desk.add("101", pid=11)
    desk.add("202", pid=22, created=2000)


def test_C16_the_tasks_window_minimised_beside_a_same_title_one_nothing_is_asked(desk, screen, where):
    aa.confirm("facebook", "王經理")
    alike(desk)
    screen.show("101", "202")
    task = as_task("e-c16")
    ref = find_button()
    where.of["101"] = MIN
    for front in ("101", OWN):
        screen.show("101", "202", front=front)
        verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
        assert not verdict["allow"] and not verdict["requires_confirmation"], front
        assert verdict["reason"] == "browser_window_ambiguous"
    out = press(ref)
    assert out["error_type"] == "browser_window_ambiguous" and desk.clicks == [] and aa.granted(task) == []


def test_C16_a_minimised_window_with_the_same_title_still_counts_as_another(desk, screen, where):
    aa.confirm("facebook", "王經理")
    alike(desk)
    screen.show("101", "202")
    as_task("e-c16-other")
    ref = find_button()
    where.of["202"] = MIN
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert verdict["allow"] and verdict["requires_confirmation"]
    assert "另外有 1 個標題相同的視窗" in verdict["summary"]
    assert window_choice.same_title_others("101") == 1


def test_with_nobody_there_a_same_title_window_put_away_still_stops_the_run(desk, screen, where):
    alike(desk)
    where.of["202"] = MIN
    screen.show("101", "202")
    assert "沒有人能確認" in window_choice.title_problem("101", attended=False)["refuse"]


# ---- E4 against the frozen rule: nothing new is chosen, nothing else is chosen silently ------
def frozen_p0d_choice(handles: list[str], front, own: bool) -> str:
    """The P0d rule as it was frozen (acedf715): the handle it chose, "" for none."""
    if not handles:
        return ""
    if len(handles) == 1:
        return handles[0]
    fg = str((front or {}).get("window_handle") or "")
    if fg and fg in handles:
        return fg
    return handles[0] if front and own else ""


@pytest.mark.parametrize("n", [1, 2, 3])
def test_against_the_frozen_rule_no_new_choice_and_no_other_visible_window(n, monkeypatch):
    handles = ["101", "202", "303"][:n]
    windows = [{"window_handle": h, "browser": "chrome", "window_title": f"{h} - Google Chrome"} for h in handles]
    fronts = [None, ("own", {"window_handle": "800"}), ("other", {"window_handle": "900"})] \
        + [("browser", {"window_handle": h}) for h in handles]
    checked = 0
    for states in itertools.product([ON, MIN, HID, UNK], repeat=n):
        state_of = dict(zip(handles, states))
        for front in fronts:
            kind, fg = front if front else ("unreadable", None)
            monkeypatch.setattr(window_choice, "SYSTEM", SimpleNamespace(
                windows=lambda: windows, foreground=lambda fg=fg: fg, is_own=lambda w, kind=kind: kind == "own"))
            monkeypatch.setattr(window_choice, "PRESENCE", SimpleNamespace(
                read=lambda w, state_of=state_of: state_of[w["window_handle"]]))
            made = window_choice.decide()
            now = str((made["window"] or {}).get("window_handle") or "")
            before = frozen_p0d_choice(handles, fg, kind == "own")
            case = (states, kind, (fg or {}).get("window_handle"))
            if now:
                assert state_of[now] == ON, f"a window not on the desktop was chosen: {case}"
                assert before, f"chosen where the frozen rule chose nothing: {case}"
                if now != before:
                    assert made["how"] == "behind_own" and state_of[before] in (MIN, HID), \
                        f"another window than the frozen rule's, and that one could be seen: {case}"
                    assert all(state_of[h] in (MIN, HID) for h in handles[:handles.index(now)]), case
            if made["how"] == "only":
                assert n == 1
            assert made["count"] == n and made["on_desktop"] == states.count(ON)
            assert made["set_aside"] == {MIN: states.count(MIN), HID: states.count(HID), UNK: states.count(UNK)}
            checked += 1
    assert checked == (4 ** n) * (3 + n)


def test_with_every_window_on_the_desktop_the_choice_is_the_frozen_one(monkeypatch):
    handles = ["101", "202", "303"]
    windows = [{"window_handle": h, "browser": "chrome", "window_title": "t"} for h in handles]
    for n in (0, 1, 2, 3):
        for kind, fg in ((None, None), ("own", {"window_handle": "800"}), ("other", {"window_handle": "900"}),
                         ("browser", {"window_handle": "202"})):
            monkeypatch.setattr(window_choice, "SYSTEM", SimpleNamespace(
                windows=lambda n=n: windows[:n], foreground=lambda fg=fg: fg, is_own=lambda w, kind=kind: kind == "own"))
            made = window_choice.choose()
            assert str((made["window"] or {}).get("window_handle") or "") == frozen_p0d_choice(handles[:n], fg, kind == "own")
            assert set(made) == {"window", "how", "count"} and made["count"] == n
            if made["window"] is not None:
                assert made["window"] is next(w for w in windows if w["window_handle"] == made["window"]["window_handle"])


# ---- E8: the choice is written down ---------------------------------------------------------
def test_E8_a_choice_and_a_refusal_both_say_what_was_set_aside(desk, screen, where, caplog):
    three(desk)
    where.of.update({"101": MIN, "303": HID})
    screen.show("101", "202", "303", front=OWN)
    as_task("e-e8")
    with caplog.at_level(logging.INFO, logger=rr.logger.name):
        assert read()["success"]
    line = next(r.getMessage() for r in caplog.records if "browser window of task" in r.getMessage())
    assert "202" in line and "behind_own" in line and "3 open" in line and "1 on the desktop" in line
    assert "'minimized': 1" in line and "'hidden': 1" in line
    caplog.clear()
    where.of["202"] = MIN
    as_task("e-e8-none")
    with caplog.at_level(logging.INFO, logger=rr.logger.name):
        assert not read()["success"]
    line = next(r.getMessage() for r in caplog.records if "no browser window chosen" in r.getMessage())
    assert "not_on_desktop" in line and "0 on the desktop" in line


def test_the_survey_names_where_every_window_is(desk, screen, where):
    three(desk)
    where.of.update({"101": MIN, "303": UNK})
    screen.show("303", "101", "202")
    assert window_choice.survey() == [{"window_handle": "303", "presence": UNK}, {"window_handle": "101", "presence": MIN},
                                      {"window_handle": "202", "presence": ON}]
    assert [w["window_handle"] for w in window_choice.candidates()] == ["202"]
    assert [w["window_handle"] for w in window_choice.browser_windows()] == ["303", "101", "202"]


# ---- C17, C18: the real reader, fed made-up answers -----------------------------------------
def _real_reader(monkeypatch, state: dict, *, pid=11, created=1000, exe=CHROME):
    monkeypatch.setattr(windows_uia, "desktop_presence", lambda handle: dict(state))
    monkeypatch.setattr(window_identity, "SYSTEM", SimpleNamespace(
        window=lambda h: {"process_id": pid, "process_path": exe, "title": "t"} if state.get("exists") else None,
        process_created=lambda p: created))
    return window_choice._real_presence({"window_handle": "101"})                      # noqa: SLF001


SEEN = {"exists": True, "visible": True, "minimized": False, "cloaked": False,
        "bounds": {"left": 0, "top": 0, "right": 800, "bottom": 600, "width": 800, "height": 600}}


def test_the_real_reader_says_on_the_desktop_only_with_every_answer(monkeypatch):
    assert _real_reader(monkeypatch, SEEN) == ON
    assert _real_reader(monkeypatch, {**SEEN, "minimized": True}) == MIN
    assert _real_reader(monkeypatch, {**SEEN, "visible": False}) == HID
    assert _real_reader(monkeypatch, {**SEEN, "cloaked": True}) == HID
    assert _real_reader(monkeypatch, {**SEEN, "bounds": {**SEEN["bounds"], "width": 0}}) == HID
    assert _real_reader(monkeypatch, {**SEEN, "bounds": {**SEEN["bounds"], "height": -1}}) == HID


def test_C17_an_identity_that_is_not_complete_is_unknown(monkeypatch):
    assert _real_reader(monkeypatch, SEEN, created=0) == UNK, "the process's start time could not be read"
    assert _real_reader(monkeypatch, SEEN, pid=0) == UNK
    assert _real_reader(monkeypatch, SEEN, exe="") == UNK
    assert _real_reader(monkeypatch, SEEN, exe=r"c:\windows\notepad.exe") == UNK, "not a browser's window"


@pytest.mark.parametrize("missing", ["visible", "minimized", "cloaked", "bounds"])
def test_C18_any_answer_missing_is_unknown(monkeypatch, missing):
    assert _real_reader(monkeypatch, {**SEEN, missing: None}) == UNK
    assert _real_reader(monkeypatch, {**SEEN, "bounds": {}}) == UNK


def test_C18_what_is_certain_is_said_even_when_the_rest_could_not_be_read(monkeypatch):
    assert _real_reader(monkeypatch, {**SEEN, "minimized": True, "cloaked": None, "bounds": None}) == MIN
    assert _real_reader(monkeypatch, {**SEEN, "visible": False, "cloaked": None}) == HID
    assert _real_reader(monkeypatch, {**SEEN, "cloaked": True, "bounds": None}) == HID


def test_a_window_that_is_not_there_or_has_no_handle_is_unknown(monkeypatch):
    gone = {"exists": False, "visible": None, "minimized": None, "cloaked": None, "bounds": None}
    assert _real_reader(monkeypatch, gone) == UNK
    assert window_choice._real_presence({}) == UNK and window_choice._real_presence(None) == UNK   # noqa: SLF001


def test_outside_the_tests_the_real_reader_is_the_one_in_use():
    spec = importlib.util.spec_from_file_location("window_choice_fresh_copy", ROOT / "app" / "browser" / "window_choice.py")
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)                    # defines; reads no window
    assert fresh.PRESENCE.read is fresh._real_presence                                 # noqa: SLF001
    assert fresh.SYSTEM.windows is fresh._real_windows                                 # noqa: SLF001
    assert set(fresh.NO_CHOICE) == {"browser_window_ambiguous", "browser_window_not_on_desktop",
                                    "browser_window_unverifiable"}
    assert set(window_choice.NO_CHOICE) <= set(rr._NO_WINDOW_FOR_THIS_TASK)            # noqa: SLF001


# ---- the driver's reading function, on a made-up Windows -------------------------------------
class FakeWindows:
    """user32 / dwmapi answers for one window; every call is counted by name."""

    def __init__(self, *, exists=True, visible=True, minimized=False, cloaked=0, dwm_result=0, rect=(0, 0, 800, 600),
                 rect_ok=True, dwm_raises=False):
        self.a = dict(exists=exists, visible=visible, minimized=minimized, cloaked=cloaked, dwm_result=dwm_result,
                      rect=rect, rect_ok=rect_ok, dwm_raises=dwm_raises)
        self.calls: list[str] = []
        self.user32 = SimpleNamespace(IsWindow=self._q("IsWindow", "exists"), IsWindowVisible=self._q("IsWindowVisible", "visible"),
                                      IsIconic=self._q("IsIconic", "minimized"), GetWindowRect=self._rect)
        # a plain function, as the real one is an object that takes `restype` / `argtypes`
        self.dwm = SimpleNamespace(DwmGetWindowAttribute=lambda *a: self._dwm(*a))
        self.ctypes = SimpleNamespace(windll=SimpleNamespace(dwmapi=self.dwm), c_long=ctypes.c_long, POINTER=ctypes.POINTER,
                                      byref=ctypes.byref, sizeof=ctypes.sizeof)

    def _q(self, name, key):
        def ask(_hwnd):
            self.calls.append(name)
            return 1 if self.a[key] else 0
        return ask

    def _rect(self, _hwnd, ref):
        self.calls.append("GetWindowRect")
        if not self.a["rect_ok"]:
            return 0
        r = ref._obj                                                                   # noqa: SLF001
        r.left, r.top, r.right, r.bottom = self.a["rect"]
        return 1

    def _dwm(self, _hwnd, attribute, ref, size):
        self.calls.append("DwmGetWindowAttribute")
        if self.a["dwm_raises"]:
            raise OSError("no dwm")
        assert attribute == 14 and size == 4
        ref._obj.value = self.a["cloaked"]                                             # noqa: SLF001
        return self.a["dwm_result"]


def _driver(monkeypatch, **answers) -> tuple[dict, FakeWindows]:
    fake = FakeWindows(**answers)
    monkeypatch.setattr(windows_uia, "_w", lambda: (fake.ctypes, wintypes, fake.user32, SimpleNamespace()))
    return windows_uia.desktop_presence("4242"), fake


def test_the_driver_reads_the_four_facts_and_touches_nothing(monkeypatch):
    out, fake = _driver(monkeypatch)
    assert out == {"exists": True, "visible": True, "minimized": False, "cloaked": False,
                   "bounds": {"left": 0, "top": 0, "right": 800, "bottom": 600, "width": 800, "height": 600}}
    assert sorted(set(fake.calls)) == ["DwmGetWindowAttribute", "GetWindowRect", "IsIconic", "IsWindow", "IsWindowVisible"]
    assert _driver(monkeypatch, minimized=True)[0]["minimized"] is True
    assert _driver(monkeypatch, visible=False)[0]["visible"] is False
    assert _driver(monkeypatch, cloaked=2)[0]["cloaked"] is True


def test_the_driver_leaves_unread_what_it_could_not_read(monkeypatch):
    assert _driver(monkeypatch, dwm_result=-2147024809)[0]["cloaked"] is None, "a failed call is not 「not cloaked」"
    assert _driver(monkeypatch, dwm_raises=True)[0]["cloaked"] is None
    assert _driver(monkeypatch, rect_ok=False)[0]["bounds"] is None
    gone, fake = _driver(monkeypatch, exists=False)
    assert gone == {"exists": False, "visible": None, "minimized": None, "cloaked": None, "bounds": None}
    assert fake.calls == ["IsWindow"]
    for bad in ("", "0", "not a number"):
        out, fake = _driver(monkeypatch)
        assert windows_uia.desktop_presence(bad)["exists"] is False

# ---- what the independent review of this round found (2026-12-01) -------------------------------
def test_a_window_list_that_cannot_be_read_is_not_no_browser_at_all(desk, screen, where, touched, launches, monkeypatch):
    """The list raised: whether a browser is open is not known. Read as 「none open」 it
    started a browser with the owner's windows open."""
    two(desk)

    def unreadable():
        raise OSError("the window list cannot be read")

    monkeypatch.setattr(window_choice, "SYSTEM", SimpleNamespace(
        windows=unreadable, foreground=lambda: None, is_own=lambda w: False))
    made = window_choice.decide()
    assert made["window"] is None and made["how"] == "unlisted" and made["count"] == 0
    assert window_choice.choose() == {"window": None, "how": "unlisted", "count": 0}
    task = as_task("e-unlisted", "打開 YouTube")
    out = read()
    assert not out["success"] and out["error_type"] == window_choice.UNVERIFIABLE
    assert "讀不到" in out["error_message"] and "沒有另外開" in out["error_message"]
    assert nothing_done(desk, task, touched, launches)
    assert window_choice.candidates() == [] and window_choice.browser_windows() == [] and window_choice.survey() == []


def test_a_listed_window_without_a_handle_counts_and_is_never_the_only_one(monkeypatch):
    whole = {"window_handle": "202", "browser": "chrome", "window_title": "乙 - Google Chrome"}
    monkeypatch.setattr(window_choice, "SYSTEM", SimpleNamespace(
        windows=lambda: [{"window_handle": "", "browser": "chrome"}, whole],
        foreground=lambda: {"window_handle": "900"}, is_own=lambda w: False))
    made = window_choice.decide()
    assert made["window"] is None and made["how"] == "ambiguous" and made["count"] == 2
    assert made["set_aside"][UNK] == 1 and window_choice.candidates() == [whole]
    # behind 小言's own window the one without a handle is in the way, and cannot be read
    monkeypatch.setattr(window_choice.SYSTEM, "is_own", lambda w: True)
    assert window_choice.decide()["how"] == "unverifiable"


@pytest.mark.parametrize("answers, where_it_is", [
    ({"minimized": 1}, MIN), ({"visible": 0}, HID), ({"cloaked": 2}, HID), ({"cloaked": 1}, HID),
    ({"visible": 1, "minimized": 0, "cloaked": 0}, ON), ({"exists": 1}, ON), ({"exists": 0}, UNK),
    ({"visible": "yes", "minimized": "", "cloaked": 0}, ON)])
def test_a_yes_is_a_yes_whatever_the_reader_hands_back(monkeypatch, answers, where_it_is):
    """The driver wraps its answers in bool today. Were it to hand back what Windows gave
    (1 for minimised, 2 for cloaked), the window must not come out as on the desktop."""
    assert _real_reader(monkeypatch, {**SEEN, **answers}) == where_it_is


# ---- E7: the same-title question is never asked where the frozen rule did not ask it ---------
def frozen_p0d_title_problem(handle: str, windows: list[dict], front, own: bool, attended: bool) -> str:
    """none | note | refuse, by the rule as frozen at acedf715."""
    title = next((w["window_title"] for w in windows if w["window_handle"] == handle), "")
    others = sum(1 for w in windows if w["window_handle"] != handle and w["window_title"] == title) if title else 0
    if not others:
        return "none"
    if not attended:
        return "refuse"
    handles = [w["window_handle"] for w in windows]
    fg = str((front or {}).get("window_handle") or "")
    on_top = fg if fg and fg in handles else (handles[0] if front and own and handles else "")
    return "note" if on_top == handle else "refuse"


def test_the_same_title_question_is_never_looser_than_the_frozen_rule(monkeypatch):
    handles = ["101", "202", "303"]
    stricter = same = 0
    for titles in itertools.product(["甲", "乙"], repeat=3):
        windows = [{"window_handle": h, "browser": "chrome", "window_title": f"{t} - Google Chrome"}
                   for h, t in zip(handles, titles)]
        for states in itertools.product([ON, MIN, HID, UNK], repeat=3):
            state_of = dict(zip(handles, states))
            for kind, fg in [("unreadable", None), ("own", {"window_handle": "800"}), ("other", {"window_handle": "900"})] \
                    + [("browser", {"window_handle": h}) for h in handles]:
                monkeypatch.setattr(window_choice, "SYSTEM", SimpleNamespace(
                    windows=lambda windows=windows: windows, foreground=lambda fg=fg: fg,
                    is_own=lambda w, kind=kind: kind == "own"))
                monkeypatch.setattr(window_choice, "PRESENCE", SimpleNamespace(
                    read=lambda w, state_of=state_of: state_of[w["window_handle"]]))
                for mine in handles:
                    for attended in (True, False):
                        got = window_choice.title_problem(mine, attended=attended)
                        now = "none" if got is None else ("note" if got.get("note") else "refuse")
                        before = frozen_p0d_title_problem(mine, windows, fg, kind == "own", attended)
                        case = (titles, states, kind, (fg or {}).get("window_handle"), mine, attended)
                        if now == "note":
                            assert before == "note", f"asked where the frozen rule refused: {case}"
                            assert state_of[mine] == ON, f"a window not on the desktop called the one on top: {case}"
                        if now == "none":
                            assert before == "none", case
                        stricter += now != before
                        same += now == before
    assert stricter > 0 and same > 0, "the enumeration compares something, and the rule did get stricter somewhere"


def test_C16_behind_the_panel_with_a_same_title_window_put_away_above_it_nothing_is_asked(desk, screen, where):
    """The task works in 202; 101 has its title, is minimised and stands first in the order;
    小言's own window is in front. The frozen rule did not ask here - neither does this one."""
    aa.confirm("facebook", "王經理")
    alike(desk)
    where.of["101"] = MIN
    screen.show("101", "202", front=OWN)
    task = as_task("e-c16-above")
    ref = find_button()
    assert bound(task) == "202"
    verdict = safety.evaluate("browser_commit_action", {"target_ref": ref})
    assert not verdict["allow"] and not verdict["requires_confirmation"]
    assert verdict["reason"] == "browser_window_ambiguous"


# ---- a tab already playing in a window that is put away -------------------------------------
def playing(monkeypatch, acted: list) -> None:
    from app.browser import tab_strip_reader
    from app.browser import windows_uia_bridge as bridge

    strips = {"101": {"full": True, "available": True, "tabs": [
                  {"tab_id": "t-1", "title": "周杰倫 - YouTube - 音訊播放中", "tab_ref": "a"}]},
              "202": {"full": True, "available": True, "tabs": [{"tab_id": "t-2", "title": "新分頁", "tab_ref": "b"}]}}
    monkeypatch.setattr(tab_strip_reader, "read_tabs", lambda h: strips[str(h)])
    monkeypatch.setattr(rr, "_other_browser_windows", lambda h: [x for x in ("101", "202") if x != str(h)])
    monkeypatch.setattr(bridge, "select_tab_item",
                        lambda win, tab_id: acted.append(("select_tab", str(win))) or {"success": True})
    monkeypatch.setattr(rr.uia, "open_url",
                        lambda win, url, **k: acted.append(("open_url", str(win))) or {"success": True})
    monkeypatch.setattr(rr, "_note_opened_tab", lambda *a, **k: None)


@pytest.mark.parametrize("put_away", [MIN, HID, UNK])
def test_a_song_is_not_opened_into_a_playing_tab_of_a_window_put_away(desk, screen, where, monkeypatch, put_away):
    two(desk)
    where.of["101"] = put_away
    screen.show("202", "101", front="202")
    acted: list = []
    playing(monkeypatch, acted)
    task = as_task("e-playing", "播放五月天的歌")
    out = rr.execute("open_url", {"url": f"https://www.youtube.com/watch?v={id(acted)}", "reuse_playing_on": "youtube"})
    assert bound(task) == "202" and out.get("opened_in") != "playing_tab"
    assert [win for _what, win in acted if win == "101"] == [], f"the window put away was acted in: {acted}"
    assert rr._playing_tab("202", "youtube") is None                                   # noqa: SLF001


def test_a_playing_tab_in_a_window_the_owner_can_see_is_still_used(desk, screen, where, monkeypatch):
    two(desk)
    screen.show("202", "101", front="202")
    acted: list = []
    playing(monkeypatch, acted)
    as_task("e-playing-seen", "播放五月天的歌")
    out = rr.execute("open_url", {"url": f"https://www.youtube.com/watch?v={id(acted)}", "reuse_playing_on": "youtube"})
    assert out.get("opened_in") == "playing_tab" and ("open_url", "101") in acted


# ---- E5: the reason reaches the owner, also through the web preflight ------------------------
def test_the_preflight_keeps_why_no_page_was_opened(desk, screen, where, touched, launches):
    from app.browser import web_task_entry as wte

    desk.add("101", pid=11)
    where.of["101"] = MIN
    screen.show("101", front=NOTEPAD)
    as_task("e-preflight", "幫我在 FB 發這篇")
    rec = wte.run(target_url="https://www.facebook.com/", goal="發文", task_id="e-preflight", task_type="social_post")
    assert rec["result"] == wte.OPEN_FAILED and rec["reason"] == window_choice.NOT_ON_DESKTOP
    assert touched == [] and launches == []
    words = rr.why_no_window(rec["reason"])
    assert "縮小在工作列" in words and "沒有另外開" in words and "打開到最前面" in words
    assert rr.why_no_window("open_failed") == "" and rr.why_no_window("") == ""


def test_the_router_says_those_words_and_not_that_the_site_never_came_up(desk, screen, where, monkeypatch):
    from app.agent import router
    from app.browser import web_task_entry as wte

    two(desk)
    screen.show("101", "202", front=NOTEPAD)
    as_task("e-router", "幫我在 FB 發這篇")
    monkeypatch.setattr(router, "_save_task_state", lambda *a, **k: None)
    for reason, said in ((window_choice.AMBIGUOUS, "2 個瀏覽器視窗"), ("open_failed", "等不到可以操作的頁面")):
        monkeypatch.setattr(wte, "run", lambda reason=reason, **k: {"result": wte.OPEN_FAILED, "reason": reason})
        out = router._web_preflight_impl("e-router", "幫我在 FB 發這篇", {"goal": "發文"}, {},              # noqa: SLF001
                                         {"target_url": "https://www.facebook.com/", "task_type": "social_post"})
        assert out["stop"] and said in out["envelope"]["friendly_message"], (reason, out["envelope"]["friendly_message"])
        assert ("等不到可以操作的頁面" in out["envelope"]["friendly_message"]) == (reason == "open_failed")


# ---- E8: also when nothing is open, and for the browser a task started ------------------------
def test_E8_no_browser_open_and_the_one_a_task_started_are_written_down(desk, screen, where, monkeypatch, caplog):
    from app.browser import system_browser_discovery as disc

    monkeypatch.setattr(disc, "discover_all", lambda: {"default_browser": "chrome", "installed": [
        {"browser": "chrome", "executable_path": r"C:\Program Files\Google\Chrome\Application\chrome.exe"}]})
    monkeypatch.setattr(rr.time, "sleep", lambda s: None)

    def start(args, **_kw):                 # the browser 「starts」: its window is on the screen at the next look
        desk.add("505", pid=55, created=5000)
        screen.show("505", front="505")

    monkeypatch.setattr(rr.subprocess, "Popen", start)
    screen.show(front=NOTEPAD)
    task = as_task("e-e8-launch", "打開 YouTube")
    with caplog.at_level(logging.INFO, logger=rr.logger.name):
        out = rr._ensure_normal_window()                                               # noqa: SLF001
    assert out["ok"] and out.get("launched") and bound(task) == "505"
    said = [r.getMessage() for r in caplog.records]
    assert any("no browser window is open" in line for line in said)
    assert any("505" in line and "started by this task" in line and "only" in line for line in said)
