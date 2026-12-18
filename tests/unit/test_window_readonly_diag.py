"""The read-only live window diagnostic, tested on a made-up screen (2026-12-01). No test
here reads a real window: the diagnostic reaches Windows only through an `Api` object, and the
guard tests ask a child process for calls that the guard refuses before they are carried out."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.integration import window_readonly_diag as diag

ROOT = Path(__file__).resolve().parent.parent.parent
GUARD = ROOT / "scripts" / "window_readonly_diag_guard"
CHROME = r"c:\program files\google\chrome\application\chrome.exe"
EXPLORER = r"c:\windows\explorer.exe"
TITLE_A = "三月報價單 - Google 試算表 - Google Chrome"
TITLE_B = "收件匣 (3) - someone@example.com - Gmail - Google Chrome"


class Screen:
    """Windows from the top of the pile down, and what Windows would answer about them."""

    def __init__(self):
        self.windows: list[dict] = []
        self.front = 0
        self.tick = 5000
        self.calls: dict[str, int] = {}
        self.input_after_calls = 0          # the owner touches the mouse after this many calls
        self.total = 0

    def add(self, hwnd, exe, cls, title, pid, *, created=None, visible=True, iconic=False, cloaked=False,
            owner=0, ex=0):
        self.windows.append({"hwnd": hwnd, "exe": exe, "class": cls, "title": title, "pid": pid,
                             "created": created if created is not None else 133_000_000_000 + pid,
                             "visible": visible, "iconic": iconic, "cloaked": cloaked, "owner": owner, "ex": ex})
        return hwnd

    def to_front(self, hwnd):
        w = self._w(hwnd)
        self.windows.remove(w)
        first_plain = next((i for i, x in enumerate(self.windows) if not x["ex"] & 0x8), len(self.windows))
        self.windows.insert(0 if w["ex"] & 0x8 else first_plain, w)
        self.front = hwnd

    def _w(self, hwnd):
        return next(w for w in self.windows if w["hwnd"] == hwnd)

    def _n(self, name):
        self.total += 1
        self.calls[name] = self.calls.get(name, 0) + 1
        if self.input_after_calls and self.total == self.input_after_calls:
            self.tick += 37

    # ---- the Api the diagnostic reads through
    def foreground(self):
        self._n("foreground")
        return self.front

    def root(self, hwnd):
        self._n("root")
        w = self._w(hwnd)
        return w["owner"] or hwnd

    def enum_top(self):
        self._n("enum_top")
        return [w["hwnd"] for w in self.windows]

    def chain(self):
        self._n("chain")
        return [w["hwnd"] for w in self.windows]

    def visible(self, h):
        self._n("visible")
        return self._w(h)["visible"]

    def iconic(self, h):
        self._n("iconic")
        return self._w(h)["iconic"]

    def cloaked(self, h):
        self._n("cloaked")
        return self._w(h)["cloaked"]

    def owner(self, h):
        self._n("owner")
        return self._w(h)["owner"]

    def exstyle(self, h):
        self._n("exstyle")
        return self._w(h)["ex"]

    def class_name(self, h):
        self._n("class_name")
        return self._w(h)["class"]

    def title_len(self, h):
        self._n("title_len")
        return len(self._w(h)["title"])

    def pid(self, h):
        self._n("pid")
        return self._w(h)["pid"]

    def exe(self, pid):
        self._n("exe")
        return next(w["exe"] for w in self.windows if w["pid"] == pid)

    def created(self, pid):
        self._n("created")
        return next(w["created"] for w in self.windows if w["pid"] == pid)

    def last_input_tick(self):
        self._n("last_input_tick")
        return self.tick


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(seconds, 0.001)


def _own_exe():
    from app import paths

    return str(paths.PROJECT_ROOT).lower().rstrip("\\") + r"\python311\pythonw.exe"


def _screen():
    """Two Chrome windows of one process, 小言's panel (topmost), File Explorer."""
    s = Screen()
    s.add(700011, _own_exe(), "TkTopLevel", "小言", 4100, ex=0x8)
    s.add(987651, CHROME, "Chrome_WidgetWin_1", TITLE_A, 3000)
    s.add(987652, CHROME, "Chrome_WidgetWin_1", TITLE_B, 3000)
    s.add(555001, EXPLORER, "CabinetWClass", "下載", 2000)
    s.add(555002, EXPLORER, "Progman", "Program Manager", 2000)
    s.front = 987651
    return s


def _wire_project(monkeypatch, s: Screen):
    """The project's own readers, fed from the made-up screen."""
    from app.browser import window_choice, window_identity
    from app.desktop import worker
    from app.desktop.drivers import windows_uia

    def info(w):
        return {"title": w["title"], "class_name": w["class"], "process_name": diag._base(w["exe"]),
                "process_path": w["exe"], "process_id": w["pid"], "window_handle": str(w["hwnd"]), "bounds": {}}

    def list_windows(max_windows=60):
        rows = [info(w) for w in s.windows if w["visible"] and w["title"] and w["class"] not in diag.SHELL_CLASSES]
        return rows[:max_windows]

    def desktop_presence(handle):
        """What the driver's reader (windows_uia.desktop_presence) would answer for this window;
        `unread` names answers Windows did not give."""
        w = next((x for x in s.windows if str(x["hwnd"]) == str(handle)), None)
        if w is None:
            return {"exists": False, "visible": None, "minimized": None, "cloaked": None, "bounds": None}
        out = {"exists": True, "visible": w["visible"], "minimized": w["iconic"], "cloaked": w["cloaked"],
               "bounds": dict(w.get("rect") or {"left": 0, "top": 0, "right": 1280, "bottom": 800,
                                                "width": 1280, "height": 800})}
        for key in w.get("unread", ()):
            out[key] = None
        return out

    monkeypatch.setattr(windows_uia, "list_windows", list_windows)
    monkeypatch.setattr(windows_uia, "get_foreground", lambda: info(s._w(s.front)) if s.front else None)
    monkeypatch.setattr(windows_uia, "desktop_presence", desktop_presence)
    monkeypatch.setattr(window_choice, "SYSTEM", SimpleNamespace(
        windows=window_choice._real_windows, foreground=window_choice._real_foreground, is_own=worker.is_xiaoyan_window))
    # the project's own reader of where a window is (P0e), fed from the made-up screen
    monkeypatch.setattr(window_choice, "PRESENCE", SimpleNamespace(read=window_choice._real_presence))
    monkeypatch.setattr(window_identity, "SYSTEM", SimpleNamespace(
        window=lambda h: next((info(w) for w in s.windows if str(w["hwnd"]) == str(h)), None),
        process_created=lambda pid: next((w["created"] for w in s.windows if w["pid"] == pid), 0)))


def _run(tmp_path, s: Screen, rounds, titles, *, on=None, timing=None, has_dir=None):
    clock = Clock()
    seen = []

    def signal(what):
        seen.append(what)
        if on:
            on(what)

    record = diag.run_session(s, rounds=rounds, titles=titles, out_dir=tmp_path, project_root=str(ROOT),
                              timing=timing or {"arrange_s": 1.0, "settle_s": 0.2, "observations": 4, "gap_s": 0.1},
                              sleep=clock.sleep, clock=clock.now, signal=signal,
                              has_dir=has_dir or (lambda p: p.lower().startswith(str(ROOT).lower())))
    return record, seen


def _checks(record, key):
    return {c["check"]: c["ok"] for c in record["rounds"][key]["checks"]}


# ---------------------------------------------------------------------------------------------
# A whole session
# ---------------------------------------------------------------------------------------------

def test_three_rounds_with_the_projects_own_code(tmp_path, monkeypatch):
    s = _screen()
    _wire_project(monkeypatch, s)
    moves = {"arrange:B": 987652, "arrange:C": 700011}
    record, seen = _run(tmp_path, s, ["A", "B", "C"], "in_memory", on=lambda w: w in moves and s.to_front(moves[w]))
    assert record["ended"] == "completed", record
    for key in "ABC":
        assert record["rounds"][key]["all_ok"], _checks(record, key)
    a, b, c = (_checks(record, k) for k in "ABC")
    assert a["front_is_a_browser_window"] and a["project_chooses_the_window_in_front"]
    assert b["front_is_another_browser_window"] and b["project_chooses_the_window_in_front"]
    assert c["front_is_a_python_window"] and c["project_knows_its_own_window"]
    assert c["project_chooses_the_browser_window_nearest_the_front"]
    assert c["browser_window_nearest_the_front_can_be_seen"] is True
    assert record["rounds"]["C"]["project"]["first_look"]["nearest_candidate"]["window"] == "W3"
    assert record["rounds"]["C"]["project"]["first_look"]["how"] == "behind_own"
    assert record["rounds"]["A"]["project"]["first_look"]["candidates_sharing_a_title"] == 0
    assert seen == ["arrange:A", "hands_off:A", "done:A", "arrange:B", "hands_off:B", "done:B",
                    "arrange:C", "hands_off:C", "done:C"]
    assert record["inputs_sent"] == 0 and record["windows_changed"] == 0


def test_the_record_holds_no_title_handle_or_folder(tmp_path, monkeypatch):
    s = _screen()
    _wire_project(monkeypatch, s)
    _run(tmp_path, s, ["A"], "in_memory")
    text = (tmp_path / "record.json").read_text(encoding="utf-8")
    for private in (TITLE_A, TITLE_B, "報價單", "someone@example.com", "987651", "987652", "700011", "3000", "4100",
                    "program files", "google\\\\chrome", "下載"):
        assert private.lower() not in text.lower(), private
    assert '"W1"' in text and "chrome.exe" in text


def test_no_title_is_read_without_the_projects_code(tmp_path):
    s = _screen()
    record, _ = _run(tmp_path, s, ["A", "D"], "none", on=lambda w: w == "arrange:D" and s.to_front(555001))
    assert record["ended"] == "completed"
    assert record["rounds"]["A"]["project"] is None
    assert _checks(record, "D")["front_is_neither_browser_nor_python"]
    assert set(s.calls) <= {"foreground", "root", "enum_top", "chain", "visible", "iconic", "cloaked", "owner",
                            "exstyle", "class_name", "title_len", "pid", "exe", "created", "last_input_tick"}


# ---------------------------------------------------------------------------------------------
# Stopping
# ---------------------------------------------------------------------------------------------

def test_the_owners_input_ends_the_session_at_once(tmp_path):
    s = _screen()
    s.input_after_calls = 40                # in the middle of the first look
    record, seen = _run(tmp_path, s, ["A", "B"], "none")
    assert record["ended"] == "stopped"
    assert record["stopped"] == {"reason": "owner_input", "during": "round_A_hands_off"}
    assert record["rounds"] == {}                                   # a cut round is not kept
    assert "arrange:B" not in seen and seen[-1] == "stopped"
    # After the input was counted, the next thing asked of Windows is the input time itself -
    # and nothing after it.
    assert s.total <= 40 + 2


def test_nothing_is_read_while_the_owner_arranges(tmp_path):
    s = _screen()
    at = {}

    def on(what):
        at[what] = s.total
        if what == "arrange:A":
            s.tick += 500                    # the owner clicks around: expected, and not looked at

    record, _ = _run(tmp_path, s, ["A"], "none", on=on)
    assert record["ended"] == "completed"
    assert at["hands_off:A"] == at["arrange:A"] == 0


def test_a_screen_that_changes_by_itself_ends_the_session(tmp_path):
    s = _screen()
    original = s.enum_top

    def enum_top():
        if s.calls.get("enum_top", 0) == 2:
            s.to_front(987652)               # another program brought a window forward; no input
        return original()

    s.enum_top = enum_top
    record, seen = _run(tmp_path, s, ["A", "D"], "none")
    assert record["stopped"]["reason"] == "screen_changed_while_hands_off"
    assert _checks(record, "A")["front_window_same_in_every_look"] is False
    assert "arrange:D" not in seen


def test_no_window_in_front_a_stop_file_and_the_time_budget(tmp_path):
    s = _screen()
    s.front = 0
    (tmp_path / "a").mkdir()
    assert _run(tmp_path / "a", s, ["A"], "none")[0]["stopped"]["reason"] == "no_foreground_window"
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "STOP").write_text("", encoding="utf-8")
    assert _run(tmp_path / "b", _screen(), ["A"], "none")[0]["stopped"] == {"reason": "stop_file", "during": "round_A_arrange"}
    watch = diag.Watch(_screen(), deadline=10.0, clock=lambda: 11.0)
    with pytest.raises(diag.Stop, match="time_budget_exceeded"):
        watch.check()


def test_an_error_while_reading_ends_the_session_without_a_retry(tmp_path):
    s = _screen()
    s.exe = lambda pid: (_ for _ in ()).throw(OSError("denied"))
    record, _ = _run(tmp_path, s, ["A", "B"], "none")
    assert record["stopped"] == {"reason": "unexpected:OSError", "during": "round_A_hands_off"}
    assert s.calls["enum_top"] == 1


# ---------------------------------------------------------------------------------------------
# What a round finds
# ---------------------------------------------------------------------------------------------

def test_several_windows_and_another_program_in_front_is_ambiguous(tmp_path, monkeypatch):
    s = _screen()
    _wire_project(monkeypatch, s)
    s.to_front(555001)
    record, _ = _run(tmp_path, s, ["D"], "in_memory")
    assert _checks(record, "D")["project_chooses_none_when_several"] is True
    assert record["rounds"]["D"]["project"]["first_look"]["how"] == "ambiguous"


def test_a_browser_window_the_title_rule_leaves_out_is_named(tmp_path, monkeypatch):
    s = _screen()
    s.add(987653, CHROME, "Chrome_WidgetWin_1", "行事曆 - Google Chrome - 工作", 3000)   # the name is not last
    s.to_front(987653)
    _wire_project(monkeypatch, s)
    record, _ = _run(tmp_path, s, ["A"], "in_memory")
    left = record["rounds"]["A"]["project"]["first_look"]["browser_windows_left_out"]
    assert [x["why"] for x in left] == ["title_does_not_end_with_the_browser_name"]
    checks = _checks(record, "A")
    assert checks["project_leaves_out_no_browser_window"] is False
    assert checks["project_chooses_the_window_in_front"] is False       # it chose none of the two it does see


def test_the_nearest_browser_window_being_minimised_is_passed_over(tmp_path, monkeypatch):
    """小言's panel in front and the browser window right behind it minimised. On P0d the project
    chose that one - a window the owner cannot see (found on the real desktop, 2026-12-01). On
    P0e it is set aside and the next window on the desktop is the one chosen."""
    s = _screen()
    s.to_front(700011)
    s._w(987651)["iconic"] = True
    _wire_project(monkeypatch, s)
    record, _ = _run(tmp_path, s, ["C"], "in_memory")
    checks, view = _checks(record, "C"), record["rounds"]["C"]["project"]["first_look"]
    assert checks["browser_window_nearest_the_front_can_be_seen"] is True
    assert checks["project_chooses_the_browser_window_nearest_the_front"] is True
    assert view["browser_windows_set_aside"] == [{"window": "W2", "presence": "minimized"}]
    assert view["chosen"] == "W3" and view["how"] == "behind_own" and view["candidates"] == ["W3"]
    assert checks["project_presence_same_as_independent"] and checks["project_leaves_out_no_browser_window"]
    assert record["rounds"]["C"]["all_ok"]


def test_a_cloaked_window_is_set_aside_and_shared_titles_are_still_counted(tmp_path, monkeypatch):
    s = _screen()
    s._w(987652)["cloaked"] = True
    s._w(987652)["title"] = TITLE_A
    _wire_project(monkeypatch, s)
    record, _ = _run(tmp_path, s, ["A"], "in_memory")
    view = record["rounds"]["A"]["project"]["first_look"]
    assert view["candidates_worth_a_look"] == [] and view["candidates"] == ["W2"]
    assert view["browser_windows_set_aside"] == [{"window": "W3", "presence": "hidden"}]
    assert view["candidates_sharing_a_title"] == 0 and view["browser_windows_sharing_a_title"] == 2
    assert view["how"] == "foreground" and view["set_aside"] == {"minimized": 0, "hidden": 1, "unknown": 0}
    assert _checks(record, "A")["project_candidates_all_plain_visible_main_windows"] is True


def test_a_project_that_still_takes_a_minimised_window_is_caught(tmp_path, monkeypatch):
    """The reading as it was before P0e (every listed window counts as on the desktop), run
    against the same screen: the diagnostic says so in three places."""
    from app.browser import window_choice

    s = _screen()
    s.to_front(700011)
    s._w(987651)["iconic"] = True
    _wire_project(monkeypatch, s)
    monkeypatch.setattr(window_choice, "PRESENCE", SimpleNamespace(read=lambda w: window_choice.ON_DESKTOP))
    record, _ = _run(tmp_path, s, ["C"], "in_memory")
    checks, view = _checks(record, "C"), record["rounds"]["C"]["project"]["first_look"]
    assert checks["project_presence_same_as_independent"] is False
    assert checks["project_candidates_all_plain_visible_main_windows"] is False
    assert checks["browser_window_nearest_the_front_can_be_seen"] is False
    assert view["presence_mismatches"] == [{"window": "W2", "project": "on_desktop", "independent": "minimized",
                                            "minimised": True, "cloaked": False, "identity_complete": True}]
    assert not record["rounds"]["C"]["all_ok"]


def test_the_two_orders_disagreeing_and_an_incomplete_identity_are_noted(tmp_path):
    s = _screen()
    s.chain = lambda: [w["hwnd"] for w in reversed(s.windows)]
    s._w(987652)["created"] = 0
    s._w(987652)["pid"] = 3001
    record, _ = _run(tmp_path, s, ["A"], "none")
    checks = _checks(record, "A")
    assert checks["order_same_both_ways"] is False and checks["identities_complete"] is False


def test_the_installed_copys_panel_seen_from_another_copy(tmp_path):
    """The panel of ANOTHER copy of 小言 (the installed one): a python window that runs from a
    folder holding app\\orb, but not under this copy's folder."""
    s = _screen()
    s._w(700011)["exe"] = r"c:\users\someone\appdata\local\programs\xiaoyanai\python311\pythonw.exe"
    s.to_front(700011)
    record, _ = _run(tmp_path, s, ["C"], "none",
                     has_dir=lambda p: p.lower() == r"c:\users\someone\appdata\local\programs\xiaoyanai\app\orb")
    checks = _checks(record, "C")
    assert checks["front_runs_from_a_copy_of_xiaoyan"] is True and checks["front_is_under_this_copy"] is False
    assert "someone" not in (tmp_path / "record.json").read_text(encoding="utf-8")


def test_a_title_that_reached_the_record_is_never_written(tmp_path):
    with pytest.raises(diag.Stop, match="private_text_in_record:window_title"):
        diag.write_record(tmp_path / "r.json", {"note": "三月報價單 - Google 試算表"}, titles=["三月報價單 - Google 試算表"], paths=[])
    with pytest.raises(diag.Stop, match="program_folder"):
        diag.write_record(tmp_path / "r.json", {"p": CHROME}, titles=[], paths=[CHROME])
    assert not (tmp_path / "r.json").exists()
    assert diag.leaks('{"kind": "python"}', titles=["python", "W1"], paths=[]) == []


# ---------------------------------------------------------------------------------------------
# The one-step mode: scenario A only, and a quiet desktop before anything is read
# ---------------------------------------------------------------------------------------------

READS_ONLY = {"foreground", "root", "enum_top", "chain", "visible", "iconic", "cloaked", "owner", "exstyle",
              "class_name", "title_len", "pid", "exe", "created", "last_input_tick"}
QUICK = {"settle_s": 1.0, "idle_s": 2.0, "ready_within_s": 8.0, "poll_s": 0.05, "observations": 4, "gap_s": 0.1}


def _single(tmp_path, s: Screen, titles="none", *, inputs_at=(), on=None, step="A"):
    """One one-step session on the made-up screen; `inputs_at`: seconds after the start at
    which the owner touches the keyboard or mouse."""
    clock = Clock()
    t0 = clock.t
    counted = s.last_input_tick

    def last_input_tick():
        return counted() + 17 * sum(1 for at in inputs_at if clock.t - t0 >= at)

    s.last_input_tick = last_input_tick
    seen, calls_at = [], {}

    def signal(what):
        seen.append(what)
        calls_at[what] = dict(s.calls)
        if on:
            on(what)

    record = diag.run_single(s, titles=titles, out_dir=tmp_path, project_root=str(ROOT), timing=QUICK,
                             sleep=clock.sleep, clock=clock.now, signal=signal, step=step,
                             has_dir=lambda p: p.lower().startswith(str(ROOT).lower()))
    return record, seen, calls_at


def _obs(record):
    return {c["check"]: c["ok"] for c in record["observation"]["checks"]}


def test_one_step_ready_after_a_quiet_desktop_then_reads(tmp_path, monkeypatch):
    s = _screen()
    _wire_project(monkeypatch, s)
    record, seen, calls_at = _single(tmp_path, s, "in_memory")
    assert record["ended"] == "completed", record
    assert record["readiness"] == {"established": True, "waited_s": 2.0, "inputs_seen_while_waiting": 0}
    assert seen == ["ready_check", "observing", "done:A"]
    assert set(calls_at["observing"]) == {"last_input_tick"}            # no window was read before it was quiet
    obs = record["observation"]
    assert obs["looks"] == 4 and obs["looks_planned"] == 4 and obs["partial"] is False and obs["all_ok"]
    assert _obs(record)["front_is_a_browser_window"] and _obs(record)["project_chooses_the_window_in_front"]


def test_one_step_input_while_settling_starts_the_quiet_period_over(tmp_path):
    s = _screen()
    record, seen, calls_at = _single(tmp_path, s, inputs_at=(0.4, 0.9))
    # A hand still leaving the mouse: counted, never ignored - and the two quiet seconds
    # are counted from the last of them.
    assert record["readiness"]["established"] is True
    assert record["readiness"]["inputs_seen_while_waiting"] == 2
    assert 2.9 <= record["readiness"]["waited_s"] <= 3.0
    assert set(calls_at["observing"]) == {"last_input_tick"}
    assert record["ended"] == "completed" and record["observation"]["looks"] == 4


def test_one_step_a_desktop_that_never_goes_quiet_reads_nothing(tmp_path):
    s = _screen()
    record, seen, _ = _single(tmp_path, s, inputs_at=tuple(0.3 + 0.5 * i for i in range(40)))
    assert record["ended"] == "not_ready"
    assert record["stopped"] == {"reason": "readiness_not_established", "during": "readiness"}
    assert record["readiness"]["established"] is False and record["readiness"]["inputs_seen_while_waiting"] >= 15
    assert 8.0 <= record["readiness"]["waited_s"] <= 8.1
    assert record["observation"] is None
    assert set(s.calls) == {"last_input_tick"}                          # not one window was read
    assert seen == ["ready_check", "not_ready"] and record["retries"] == 0


def test_one_step_input_while_observing_ends_it_at_once(tmp_path):
    s = _screen()
    record, seen, _ = _single(tmp_path, s, inputs_at=(2.17,))           # between the second and third look
    assert record["ended"] == "stopped"
    assert record["stopped"] == {"reason": "owner_input", "during": "observation"}
    obs = record["observation"]
    assert obs["looks"] == 2 and obs["partial"] is True                 # what was read before it is kept, marked
    assert s.calls["enum_top"] == 2                                     # and nothing was read after it
    assert seen == ["ready_check", "observing", "stopped"]


def test_one_step_a_look_cut_by_input_is_thrown_away(tmp_path):
    s = _screen()

    def on(what):
        if what == "observing":
            s.input_after_calls = s.total + 30                          # in the middle of the first look

    record, seen, _ = _single(tmp_path, s, on=on)
    assert record["stopped"] == {"reason": "owner_input", "during": "observation"}
    assert record["observation"] is None and s.calls["enum_top"] == 1
    assert s.total <= s.input_after_calls + 2
    assert seen.count("stopped") == 1 and "done:A" not in seen


def test_one_step_is_exactly_one_step_and_is_never_tried_again(tmp_path):
    import inspect

    assert "rounds" not in inspect.signature(diag.run_single).parameters
    s = _screen()
    (tmp_path / "one").mkdir()
    record, seen, _ = _single(tmp_path / "one", s)
    assert record["step"] == "A" and record["scope"] == diag.SCOPE_SINGLE and "rounds" not in record
    assert not any(x.startswith("arrange") or x.startswith("hands_off") for x in seen)
    assert seen.count("ready_check") == 1 and seen.count("observing") == 1 and record["retries"] == 0
    # the approval of the one-step mode: scenario A and nothing else, used once
    with pytest.raises(ValueError):
        diag.grant(tmp_path / "x", "好", titles="none", rounds=["A", "B"], single=True)
    diag.grant(tmp_path / "ok", "我同意執行一次只跑 A 的唯讀診斷", titles="in_memory", rounds=["A"], single=True)
    got = diag.take_approval(tmp_path / "ok")
    assert got["scope"] == diag.SCOPE_SINGLE and got["rounds"] == ["A"]
    with pytest.raises(diag.Stop, match="approval_already_used"):
        diag.take_approval(tmp_path / "ok")
    (tmp_path / "bent").mkdir()
    (tmp_path / "bent" / "approval.json").write_text(json.dumps(
        {"scope": diag.SCOPE_SINGLE, "owner_words": "好", "titles": "none", "rounds": ["A", "B"],
         "granted_at": __import__("time").time(), "state": "unused"}), encoding="utf-8")
    with pytest.raises(diag.Stop, match="approval_for_something_else"):
        diag.take_approval(tmp_path / "bent")
    # the earlier several-step mode is still there, under its own scope
    diag.grant(tmp_path / "seq", "好", titles="none", rounds=["A", "B", "C", "D"])
    assert diag.take_approval(tmp_path / "seq")["scope"] == diag.SCOPE


def test_one_step_asks_only_reading_questions_and_writes_nothing_private(tmp_path, monkeypatch, capsys):
    s = _screen()
    _wire_project(monkeypatch, s)
    record, seen, _ = _single(tmp_path, s, "in_memory")
    assert set(s.calls) <= READS_ONLY
    text = (tmp_path / "record.json").read_text(encoding="utf-8") + " ".join(seen)
    for private in (TITLE_A, TITLE_B, "報價單", "someone@example.com", "987651", "987652", "700011",
                    "program files", "google\\\\chrome", "下載"):
        assert private.lower() not in text.lower(), private
    assert record["inputs_sent"] == 0 and record["windows_changed"] == 0
    # what the entry prints for each moment is its own fixed line - nothing read from a window
    import importlib.util
    import winsound

    monkeypatch.setattr(winsound, "Beep", lambda *_a: None)
    spec = importlib.util.spec_from_file_location("windiag_entry", ROOT / "scripts" / "window_readonly_live_diag.py")
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    for what in ("ready_check", "observing", "not_ready", "stopped", "done:A"):
        entry._signal(what)
    printed = capsys.readouterr().out
    assert printed.count("\n") == 5 and TITLE_A not in printed and "chrome" not in printed.lower()


def test_the_guard_log_keeps_no_argument_of_a_refused_call(tmp_path):
    code, log = _under_guard("none", "import ctypes; ctypes.windll.user32.SetWindowTextW(0, 'SECRET-TITLE-XYZ')", tmp_path)
    assert code == 97 and log[-1]["what"] == "user32.SetWindowTextW"
    assert "SECRET-TITLE-XYZ" not in json.dumps(log, ensure_ascii=False)


# ---------------------------------------------------------------------------------------------
# The approval is used once
# ---------------------------------------------------------------------------------------------

def test_an_approval_is_one_run(tmp_path):
    with pytest.raises(diag.Stop, match="not_approved"):
        diag.take_approval(tmp_path)
    with pytest.raises(ValueError):
        diag.grant(tmp_path, "  ", titles="none", rounds=["A"])
    diag.grant(tmp_path, "我同意執行一次唯讀視窗診斷", titles="none", rounds=["A", "C"])
    with pytest.raises(FileExistsError):
        diag.grant(tmp_path, "再一次", titles="none", rounds=["A"])
    got = diag.take_approval(tmp_path)
    assert got["rounds"] == ["A", "C"] and got["titles"] == "none"
    with pytest.raises(diag.Stop, match="approval_already_used"):
        diag.take_approval(tmp_path)


def test_an_old_approval_and_a_folder_that_already_ran_are_refused(tmp_path):
    (tmp_path / "old").mkdir()
    diag.grant(tmp_path / "old", "好", titles="none", rounds=["A"], clock=lambda: 1000.0)
    with pytest.raises(diag.Stop, match="approval_too_old"):
        diag.take_approval(tmp_path / "old", clock=lambda: 1000.0 + diag.APPROVAL_GOOD_FOR_S + 1)
    (tmp_path / "ran").mkdir()
    diag.grant(tmp_path / "ran", "好", titles="none", rounds=["A"])
    (tmp_path / "ran" / "record.json").write_text("{}", encoding="utf-8")
    with pytest.raises(diag.Stop, match="this_folder_already_ran"):
        diag.take_approval(tmp_path / "ran")


# ---------------------------------------------------------------------------------------------
# What the diagnostic may ask of Windows, and the guard under it
# ---------------------------------------------------------------------------------------------

def _guard_set(name: str) -> set[str]:
    text = (GUARD / "sitecustomize.py").read_text(encoding="utf-8")
    body = re.search(name + r" = frozenset\(\{(.*?)\}\)", text, re.S).group(1)
    return set(re.findall(r'"(\w+)"', body))


def test_the_diagnostic_names_only_reading_functions():
    source = (ROOT / "tests" / "integration" / "window_readonly_diag.py").read_text(encoding="utf-8")
    assert set(diag.Win32.READS) == _guard_set("USER32_READS")
    for name in ("SendInput", "keybd_event", "mouse_event", "SetCursorPos", "SetForegroundWindow", "SetFocus",
                 "BringWindowToTop", "AttachThreadInput", "ShowWindow", "SetWindowPos", "MoveWindow", "PostMessage",
                 "SendMessage", "CloseWindow", "DestroyWindow", "GetWindowTextW", "SetWindowsHookEx", "BitBlt",
                 "PrintWindow", "GetDC", "OpenClipboard", "EnumChildWindows", "CoCreateInstance", "subprocess", "socket"):
        assert name not in source, name
    named = set(re.findall(r'"(\w+)": \([ukd],', source))
    assert named - {"OpenProcess", "CloseHandle", "QueryFullProcessImageNameW", "GetProcessTimes"} \
        == set(diag.Win32.READS) | {"DwmGetWindowAttribute"}
    assert not (_guard_set("USER32_READS") | _guard_set("USER32_PROJECT_READS")) & {
        "SendInput", "SetForegroundWindow", "PostMessageW", "SendMessageW", "ShowWindow", "SetWindowPos", "SetCursorPos"}


class _FakeFunction:
    def __init__(self, impl):
        self.impl, self.restype, self.argtypes = impl, None, None

    def __call__(self, *args):
        return self.impl(*args)


class _FakeLibrary:
    def __init__(self, impls: dict):
        self._impls = impls

    def __getattr__(self, name):
        fn = _FakeFunction(self._impls[name])       # a name the diagnostic may not ask for: KeyError
        setattr(self, name, fn)
        return fn


def test_the_real_reader_asks_windows_the_right_questions(monkeypatch):
    """`Win32` against stand-in libraries: every method, with the constants it passes. What
    real Windows answers is for the live run; this is that nothing is mistyped."""
    import ctypes

    asked = []

    def enum_windows(callback, _l):
        return [callback(h, 0) for h in (11, 12)] and 1

    def class_name(_h, buf, _n):
        buf.value = "Chrome_WidgetWin_1"
        return 18

    def thread_process(_h, ref):
        ref._obj.value = 3000
        return 9

    def last_input(ref):
        ref._obj.dwTime = 777
        return 1

    def open_process(access, inherit, pid):
        asked.append(("OpenProcess", access, bool(inherit), pid))
        return 55

    def image_name(_h, _flags, buf, _size):
        buf.value = CHROME
        return 1

    def process_times(_h, made, _gone, _kern, _user):
        made._obj.dwHighDateTime, made._obj.dwLowDateTime = 1, 2
        return 1

    def cloaked(_h, attribute, ref, size):
        asked.append(("DwmGetWindowAttribute", attribute, size))
        ref._obj.value = 1
        return 0

    libs = {
        "user32": _FakeLibrary({
            "GetForegroundWindow": lambda: 11, "GetAncestor": lambda h, flag: {2: 11}[flag],
            "EnumWindows": enum_windows, "GetTopWindow": lambda h: 11 if h is None else 0,
            "GetWindow": lambda h, cmd: {(11, 2): 12, (12, 2): 0, (11, 4): 0, (12, 4): 11}[(h, cmd)],
            "IsWindowVisible": lambda h: 1, "IsIconic": lambda h: 0, "GetClassNameW": class_name,
            "GetWindowTextLengthW": lambda h: 5, "GetWindowThreadProcessId": thread_process,
            "GetWindowLongW": lambda h, index: {-20: 0x88}[index], "GetLastInputInfo": last_input}),
        "kernel32": _FakeLibrary({"OpenProcess": open_process, "CloseHandle": lambda h: 1,
                                  "QueryFullProcessImageNameW": image_name, "GetProcessTimes": process_times}),
        "dwmapi": _FakeLibrary({"DwmGetWindowAttribute": cloaked}),
    }
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, **_k: libs[name])
    api = diag.Win32()
    assert api.foreground() == 11 and api.root(11) == 11
    assert api.enum_top() == [11, 12] and api.chain() == [11, 12]
    assert api.visible(11) is True and api.iconic(11) is False and api.cloaked(11) is True
    assert api.owner(12) == 11 and api.owner(11) == 0
    assert api.exstyle(11) == 0x88 and api.class_name(11) == "Chrome_WidgetWin_1" and api.title_len(11) == 5
    assert api.pid(11) == 3000 and api.exe(3000) == CHROME and api.created(3000) == (1 << 32) | 2
    assert api.last_input_tick() == 777
    assert [a for a in asked if a[0] == "OpenProcess"] == [("OpenProcess", 0x1000, False, 3000)] * 2
    assert ("DwmGetWindowAttribute", 14, 4) in asked
    assert set(api.calls) <= set(diag.Win32.READS) | {"OpenProcess", "CloseHandle", "QueryFullProcessImageNameW",
                                                      "GetProcessTimes", "DwmGetWindowAttribute"}
    # and through the whole reader: one look at this two-window screen
    look = diag.read_once(api, diag.Watch(api), diag.Labels(), project_root=str(ROOT), has_dir=lambda _p: False)
    assert look["seen"]["counts"] == {"top_level": 2, "listed": 2, "browser": 2, "python": 0}
    assert look["seen"]["order_same_both_ways"] is True and look["seen"]["front"]["kind"] == "browser"


def _under_guard(mode: str, code: str, tmp_path) -> tuple[int, list[dict]]:
    log = tmp_path / f"guard_{mode}_{abs(hash(code))}.jsonl"
    env = {**os.environ, "PYTHONPATH": str(GUARD), "XIAOYAN_WINDIAG_GUARD_LOG": str(log),
           "XIAOYAN_WINDIAG_GUARD_MODE": mode}
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    return done.returncode, [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]


REFUSED = {
    "an input, on the shared handle": "import ctypes; ctypes.windll.user32.SendInput(0, None, 0)",
    "taking the front, on a private handle": "import ctypes; ctypes.WinDLL('user32').SetForegroundWindow(0)",
    "a message": "import ctypes; ctypes.WinDLL('user32').PostMessageW(0, 0x10, 0, 0)",
    "a window title": "import ctypes; ctypes.windll.user32.GetWindowTextW(0, None, 0)",
    "another process's memory": "import ctypes; ctypes.WinDLL('kernel32').OpenProcess(0x1F0FFF, False, 4)",
    "ending a process": "import ctypes; ctypes.WinDLL('kernel32').TerminateProcess(0, 0)",
    "UI Automation's library": "import ctypes; ctypes.WinDLL('oleacc').AccessibleObjectFromWindow(0, 0, None, None)",
    "a picture of the screen": "import ctypes; ctypes.WinDLL('gdi32').BitBlt(0, 0, 0, 0, 0, 0, 0, 0, 0)",
    "the network": "import socket; socket.socket().connect(('127.0.0.1', 9))",
    "starting a program": "import subprocess; subprocess.Popen(['cmd', '/c', 'ver'])",
    "an automation library": "import comtypes",
}


@pytest.mark.parametrize("what", sorted(REFUSED))
def test_the_guard_refuses_and_ends_the_process(what, tmp_path):
    code, log = _under_guard("none", REFUSED[what], tmp_path)
    assert code == 97, (what, code)
    assert log[0]["event"] == "GUARD_INSTALLED" and log[0]["before_project_import"] is True
    assert log[-1]["event"] == "BLOCKED_AND_STOPPED", what
    assert not any(e["event"] == "PROCESS_ENDED_NORMALLY" for e in log)


def test_in_dry_mode_even_the_reading_calls_are_refused(tmp_path):
    for call in ("ctypes.windll.user32.GetForegroundWindow()", "ctypes.WinDLL('user32').EnumWindows(None, 0)",
                 "ctypes.WinDLL('dwmapi').DwmGetWindowAttribute(0, 14, None, 4)",
                 "ctypes.WinDLL('kernel32').OpenProcess(0x1000, False, 4)"):
        code, log = _under_guard("dry", "import ctypes; " + call, tmp_path)
        assert code == 97 and log[-1]["event"] == "BLOCKED_AND_STOPPED", call


def test_what_is_let_through_is_counted_and_looking_up_is_not_a_call(tmp_path):
    # Its own process, asked only for what a run asks of any process (0x1000): let through,
    # counted. Setting the types of a refused function is not a call and stops nothing.
    code, log = _under_guard("none", (
        "import ctypes, os\n"
        "from ctypes import wintypes\n"
        "u = ctypes.windll.user32\n"
        "u.SetForegroundWindow.argtypes = [wintypes.HWND]\n"
        "k = ctypes.WinDLL('kernel32')\n"
        "k.OpenProcess.restype = wintypes.HANDLE\n"
        "k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]\n"
        "h = k.OpenProcess(0x1000, False, os.getpid())\n"
        "assert h\n"
        "k.CloseHandle.argtypes = [wintypes.HANDLE]\n"
        "k.CloseHandle(h)\n"
        "import platform; platform.uname()\n"), tmp_path)
    assert code == 0, log
    assert log[-1] == {**log[-1], "event": "PROCESS_ENDED_NORMALLY", "blocked": 0, "let_through": {"kernel32.OpenProcess": 1}}
    assert "GetWindowTextW" not in log[0]["user32_let_through"]
    code, log = _under_guard("in_memory", "pass", tmp_path)
    assert code == 0 and "GetWindowTextW" in log[0]["user32_let_through"]

# ---------------------------------------------------------------------------------------------
# The presence step (P0e)
# ---------------------------------------------------------------------------------------------

def _desk_like_the_owners():
    """小言's panel (topmost), another program in front, and six Chrome windows of one process:
    two minimised ones stand ABOVE visible ones, one is on another virtual desktop (cloaked),
    two share a title - the shape the first real reading found (2026-12-01)."""
    s = Screen()
    s.add(700011, _own_exe(), "TkTopLevel", "小言", 4100, ex=0x8)
    s.add(555001, EXPLORER, "CabinetWClass", "下載", 2000)
    s.add(987651, CHROME, "Chrome_WidgetWin_1", TITLE_A, 3000)
    s.add(987652, CHROME, "Chrome_WidgetWin_1", TITLE_B, 3000, iconic=True)
    s.add(987653, CHROME, "Chrome_WidgetWin_1", TITLE_B, 3000, iconic=True)
    s.add(987654, CHROME, "Chrome_WidgetWin_1", "新分頁 - Google Chrome", 3000)
    s.add(987655, CHROME, "Chrome_WidgetWin_1", "地圖 - Google Chrome", 3000, cloaked=True)
    s.add(987656, CHROME, "Chrome_WidgetWin_1", "天氣 - Google Chrome", 3000)
    s.front = 555001
    return s


def test_the_presence_step_reads_where_every_browser_window_is(tmp_path, monkeypatch):
    s = _desk_like_the_owners()
    _wire_project(monkeypatch, s)
    record, seen, calls_at = _single(tmp_path, s, "in_memory", step="P")
    assert record["ended"] == "completed" and record["scope"] == diag.SCOPE_P0E and record["step"] == "P", record
    assert seen == ["ready_check", "observing", "done:P"] and set(calls_at["observing"]) == {"last_input_tick"}
    obs = record["observation"]
    assert obs["expected"] == "anything_in_front" and obs["looks"] == 4 and obs["partial"] is False
    view = obs["project"]["first_look"]
    assert view["presence"] == [
        {"window": "W3", "project": "on_desktop", "independent": "on_desktop"},
        {"window": "W4", "project": "minimized", "independent": "minimized"},
        {"window": "W5", "project": "minimized", "independent": "minimized"},
        {"window": "W6", "project": "on_desktop", "independent": "on_desktop"},
        {"window": "W7", "project": "hidden", "independent": "hidden"},
        {"window": "W8", "project": "on_desktop", "independent": "on_desktop"}]
    assert view["presence_mismatches"] == [] and view["candidates"] == ["W3", "W6", "W8"]
    assert view["count"] == 6 and view["on_desktop"] == 3
    assert view["set_aside"] == {"minimized": 2, "hidden": 1, "unknown": 0}
    assert view["how"] == "ambiguous" and view["chosen"] is None        # another program is in front
    assert view["browser_windows_left_out"] == [] and view["candidates_worth_a_look"] == []
    assert view["browser_windows_sharing_a_title"] == 2
    checks = _obs(record)
    for name in ("project_presence_same_as_independent", "project_reads_no_window_as_unknown",
                 "project_candidates_are_the_windows_on_the_desktop", "project_choice_follows_the_rules",
                 "project_presence_same_in_every_look", "project_leaves_out_no_browser_window",
                 "project_candidates_all_plain_visible_main_windows", "project_identities_complete"):
        assert checks[name] is True, name
    assert checks["project_choice_is_on_the_desktop"] is None           # nothing was chosen
    assert "front_is_a_browser_window" not in checks, "this step expects nothing of the window in front"
    assert obs["all_ok"] and set(s.calls) <= READS_ONLY


def test_the_presence_step_behind_the_panel_passes_over_the_minimised_windows(tmp_path, monkeypatch):
    s = _desk_like_the_owners()
    s._w(987651)["iconic"] = True                       # now the first THREE in the order are minimised
    s.to_front(700011)
    _wire_project(monkeypatch, s)
    record, _, _ = _single(tmp_path, s, "in_memory", step="P")
    view, checks = record["observation"]["project"]["first_look"], _obs(record)
    assert view["how"] == "behind_own" and view["chosen"] == "W5" and view["front_is_xiaoyans_own"] is True   # 987654
    assert checks["project_choice_is_on_the_desktop"] is True and checks["project_choice_follows_the_rules"] is True
    assert record["observation"]["all_ok"]


def test_the_presence_step_says_when_the_project_cannot_read_a_window(tmp_path, monkeypatch):
    """Windows would not say whether one plainly visible window is cloaked: the project reads
    it as unknown. That is the reading that would leave the browser unusable - named, with the
    window's label and nothing else."""
    s = _desk_like_the_owners()
    s._w(987654)["unread"] = ("cloaked",)
    s.to_front(700011)
    _wire_project(monkeypatch, s)
    record, _, _ = _single(tmp_path, s, "in_memory", step="P")
    view, checks = record["observation"]["project"]["first_look"], _obs(record)
    assert checks["project_reads_no_window_as_unknown"] is False
    assert checks["project_presence_same_as_independent"] is False
    assert view["presence_mismatches"] == [{"window": "W5", "project": "unknown", "independent": "on_desktop",
                                            "minimised": False, "cloaked": False, "identity_complete": True}]
    # behind the panel: the first browser window is on the desktop, so it is still the one chosen
    assert view["how"] == "behind_own" and view["chosen"] == "W2" and checks["project_choice_follows_the_rules"] is True
    assert record["observation"]["all_ok"] is False


def test_the_presence_step_with_every_window_unreadable_chooses_nothing(tmp_path, monkeypatch):
    s = _screen()
    for h in (987651, 987652):
        s._w(h)["unread"] = ("cloaked",)
    s.to_front(700011)
    _wire_project(monkeypatch, s)
    record, _, _ = _single(tmp_path, s, "in_memory", step="P")
    view, checks = record["observation"]["project"]["first_look"], _obs(record)
    assert view["how"] == "unverifiable" and view["chosen"] is None and view["candidates"] == []
    assert view["set_aside"] == {"minimized": 0, "hidden": 0, "unknown": 2}
    assert checks["project_reads_no_window_as_unknown"] is False and checks["project_choice_follows_the_rules"] is True


def test_the_presence_step_keeps_the_input_protection(tmp_path, monkeypatch):
    s = _desk_like_the_owners()
    _wire_project(monkeypatch, s)
    (tmp_path / "busy").mkdir()
    record, seen, _ = _single(tmp_path / "busy", s, "in_memory", step="P",
                              inputs_at=tuple(0.3 + 0.5 * i for i in range(40)))
    assert record["ended"] == "not_ready" and record["observation"] is None
    assert set(s.calls) == {"last_input_tick"} and seen == ["ready_check", "not_ready"]
    s2 = _desk_like_the_owners()
    _wire_project(monkeypatch, s2)
    (tmp_path / "cut").mkdir()
    record, seen, _ = _single(tmp_path / "cut", s2, "in_memory", step="P", inputs_at=(2.17,))
    assert record["stopped"] == {"reason": "owner_input", "during": "observation"}
    assert record["observation"]["partial"] is True and record["observation"]["looks"] == 2
    assert s2.calls["enum_top"] == 2 and seen == ["ready_check", "observing", "stopped"] and record["retries"] == 0


def test_the_presence_step_writes_nothing_private(tmp_path, monkeypatch):
    s = _desk_like_the_owners()
    _wire_project(monkeypatch, s)
    record, seen, _ = _single(tmp_path, s, "in_memory", step="P")
    text = (tmp_path / "record.json").read_text(encoding="utf-8") + " ".join(seen)
    for private in (TITLE_A, TITLE_B, "報價單", "someone@example.com", "新分頁", "地圖", "天氣", "987651", "987654",
                    "700011", "3000", "4100", "program files", "google\\\\chrome", "下載"):
        assert private.lower() not in text.lower(), private
    assert record["inputs_sent"] == 0 and record["windows_changed"] == 0
    strings = re.findall(r'"((?:[^"\\]|\\.)*)"', text)
    assert all(all(ord(ch) < 128 for ch in x) for x in strings), "only this module's own plain words are written"


def test_the_presence_step_is_its_own_approval_and_needs_the_projects_code(tmp_path):
    with pytest.raises(ValueError):
        diag.run_single(Screen(), titles="none", out_dir=tmp_path, project_root=str(ROOT), step="P")
    with pytest.raises(ValueError):
        diag.run_single(Screen(), titles="in_memory", out_dir=tmp_path, project_root=str(ROOT), step="B")
    for bad in (dict(titles="none", rounds=["P"]), dict(titles="in_memory", rounds=["A"]),
                dict(titles="in_memory", rounds=["P", "A"]), dict(titles="in_memory", rounds=["P"], single=True)):
        with pytest.raises(ValueError):
            diag.grant(tmp_path / "bad", "好", presence=True, **bad)
    with pytest.raises(ValueError):
        diag.grant(tmp_path / "bad", "好", titles="in_memory", rounds=["P"])          # P only with its own scope
    diag.grant(tmp_path / "ok", "我同意執行一次 P0e 的唯讀狀態診斷", titles="in_memory", rounds=["P"], presence=True)
    got = diag.take_approval(tmp_path / "ok")
    assert got["scope"] == diag.SCOPE_P0E and diag.STEP_OF_SCOPE[got["scope"]] == "P"
    with pytest.raises(diag.Stop, match="approval_already_used"):
        diag.take_approval(tmp_path / "ok")
    # an approval of another scope never starts this step, and a bent one starts nothing
    diag.grant(tmp_path / "a", "好", titles="in_memory", rounds=["A"], single=True)
    assert diag.STEP_OF_SCOPE[diag.take_approval(tmp_path / "a")["scope"]] == "A"
    for n, bent in enumerate(({"scope": diag.SCOPE_P0E, "titles": "none", "rounds": ["P"]},
                              {"scope": diag.SCOPE_P0E, "titles": "in_memory", "rounds": ["A"]},
                              {"scope": diag.SCOPE, "titles": "in_memory", "rounds": ["P"]},
                              {"scope": diag.SCOPE_SINGLE, "titles": "in_memory", "rounds": ["P"]})):
        folder = tmp_path / f"bent{n}"
        folder.mkdir()
        (folder / "approval.json").write_text(json.dumps(
            {**bent, "owner_words": "好", "granted_at": __import__("time").time(), "state": "unused"}), encoding="utf-8")
        with pytest.raises(diag.Stop, match="approval_for_something_else"):
            diag.take_approval(folder)
    assert len({diag.SCOPE, diag.SCOPE_SINGLE, diag.SCOPE_P0E}) == 3


# ---- this module's own statement of the P0e rule, beside the project's --------------------------
def test_where_the_independent_reading_puts_a_window():
    seen = {"minimised": False, "cloaked": False, "identity_complete": True}
    assert diag.expected_presence(seen) == "on_desktop"
    assert diag.expected_presence({**seen, "minimised": True, "cloaked": True, "identity_complete": False}) == "minimized"
    assert diag.expected_presence({**seen, "cloaked": True, "identity_complete": False}) == "hidden"
    assert diag.expected_presence({**seen, "identity_complete": False}) == "unknown"


def test_the_rule_as_the_diagnostic_states_it_is_the_rule_the_project_follows(monkeypatch):
    """Two statements of P0e written apart - the diagnostic's and the product's - give the
    same answer for every screen of up to three windows. Offline: both read stand-ins."""
    import itertools

    from app.browser import window_choice

    handles = [101, 202, 303]
    compared = 0
    for n in (0, 1, 2, 3):
        windows = [{"window_handle": str(h), "browser": "chrome", "window_title": "t"} for h in handles[:n]]
        for states in itertools.product(diag.PRESENCES, repeat=n):
            where = {str(h): st for h, st in zip(handles, states)}
            for kind, front in [("none", 0), ("own", 800), ("other", 900)] + [("browser", h) for h in handles[:n]]:
                monkeypatch.setattr(window_choice, "SYSTEM", SimpleNamespace(
                    windows=lambda windows=windows: windows,
                    foreground=lambda front=front: {"window_handle": str(front)} if front else None,
                    is_own=lambda w, kind=kind: kind == "own"))
                monkeypatch.setattr(window_choice, "PRESENCE", SimpleNamespace(
                    read=lambda w, where=where: where[w["window_handle"]]))
                made = window_choice.decide()
                got = (made["how"], int((made["window"] or {}).get("window_handle") or 0))
                order = [(h, where[str(h)]) for h in handles[:n]]
                assert diag.expected_choice(order, front, kind == "own") == got, (states, kind, front)
                compared += 1
    assert compared == sum((4 ** n) * (3 + n) for n in (0, 1, 2, 3))


# ---- the entry and the guard, for the P0e implementation ----------------------------------------
def _entry():
    import importlib.util

    spec = importlib.util.spec_from_file_location("windiag_entry_p0e", ROOT / "scripts" / "window_readonly_live_diag.py")
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    return entry


def test_a_run_is_held_to_the_newest_frozen_implementation():
    entry = _entry()
    assert entry.FROZEN_AS == "P0f" and entry.MANIFEST.name == "Xiaoyan_Browser_Target_Binding_P0f_Manifest_20261202.json"
    assert set(entry.PINNED) == {"app/browser/window_choice.py", "app/browser/window_identity.py",
                                 "app/desktop/worker.py", "app/desktop/drivers/windows_uia.py"}
    pinned = entry.pins()                                # reads files only
    for rel in entry.PINNED:
        assert pinned[rel]["same"] is True and len(pinned[rel]["frozen"]) == 64, rel
    manifest = json.loads(entry.MANIFEST.read_text(encoding="utf-8"))
    assert manifest["implementation"]["previous_freeze"] == "30cb1ba9"
    assert "app/desktop/worker.py" in manifest["implementation"]["changed_in_this_round"]


def test_the_grant_command_writes_the_presence_approval(tmp_path):
    entry = _entry()
    words = tmp_path / "words.txt"
    words.write_text("我同意執行一次 P0e 的唯讀狀態診斷", encoding="utf-8")
    assert entry.grant(tmp_path / "run", "in_memory", "", words, presence=True) == 0
    rec = json.loads((tmp_path / "run" / "approval.json").read_text(encoding="utf-8"))
    assert rec["scope"] == diag.SCOPE_P0E and rec["rounds"] == ["P"] and rec["titles"] == "in_memory" and rec["state"] == "unused"


def test_what_the_p0e_reader_asks_of_windows_is_on_the_guards_reading_list(tmp_path):
    """The project's new reader (windows_uia.desktop_presence) is run by the diagnostic in
    in_memory mode. Every function it calls must already be one the outer guard lets through
    there - read from the two sources, and from the guard's own start line."""
    import inspect

    from app.desktop.drivers import windows_uia

    source = inspect.getsource(windows_uia.desktop_presence) + inspect.getsource(windows_uia._rect)
    asked_user32 = set(re.findall(r"\bu\.([A-Za-z]+)\(", source))
    asked_dwm = set(re.findall(r"\bdwm\.([A-Za-z]+)\(", source))
    assert asked_user32 == {"IsWindow", "IsWindowVisible", "IsIconic", "GetWindowRect"} and asked_dwm == {"DwmGetWindowAttribute"}
    code, log = _under_guard("in_memory", (
        "from app.desktop.drivers import windows_uia\n"
        "windows_uia._w()\n"                                   # binds the signatures: looking up is not a call
        "assert windows_uia.desktop_presence('0')['exists'] is False\n"   # no handle: nothing is asked of Windows
        "assert windows_uia.desktop_presence('not a number')['exists'] is False\n"), tmp_path)
    assert code == 0, log
    assert log[-1]["event"] == "PROCESS_ENDED_NORMALLY" and log[-1]["blocked"] == 0 and log[-1]["let_through"] == {}
    assert asked_user32 <= set(log[0]["user32_let_through"])
    guard = (GUARD / "sitecustomize.py").read_text(encoding="utf-8")
    assert re.search(r'DWMAPI_READS = frozenset\(\{"DwmGetWindowAttribute"\}\)', guard)
    # ...and none of them in the mode that reads no title, nor in a dry check
    code, log = _under_guard("none", "pass", tmp_path)
    assert not {"IsWindow", "GetWindowRect"} & set(log[0]["user32_let_through"])
