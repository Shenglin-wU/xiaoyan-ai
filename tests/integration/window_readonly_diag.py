"""The first live check of browser-window selection: reading only (prepared 2026-12-01, NOT run).

Everything P0-P0d decided about "which window" was proven against a simulated screen. This
reads the real one - and does nothing else. It never opens, focuses, moves, clicks, types
into or closes a window, never reads a page, an address, an account or a picture of the
screen, and never talks to UI Automation. What it reads, per top-level window:

    visible / minimised / cloaked / owned / tool / topmost, the window class, whether it HAS
    a title (the length, not the text), its process id, that process's program and start time,
    the order Windows lists windows in (two ways), which window is in front, and the time of
    the last keyboard or mouse input (to stop when the owner uses the computer).

Two modes, chosen by the owner's approval:

  none        no title is read at all (the outer guard refuses the call). The project's own
              window-selection code reads titles, so it is NOT exercised: only this module's
              independent reading is recorded.
  in_memory   the project's own code runs (window_choice.choose, window_identity.read,
              is_xiaoyan_window), which reads titles to tell a browser's main window from its
              pop-ups. A title lives in memory for the comparison and is never written, shown
              or logged; the record is searched for every title before it is saved.

What is written: labels (W1, P1 ...) instead of handles and process ids, the program's file
name for browser and python windows only, yes / no facts, counts. No title, path, address,
account, page text or picture.

A session is rounds. Before each round the owner arranges the screen (nothing is read then);
during a round the owner keeps hands off, and the first keyboard or mouse input - anyone's -
ends the whole session at once. Nothing is retried and no later round starts.

Windows is reached only through an `Api` object, so every rule here is tested offline with a
made-up screen (tests/unit/test_window_readonly_diag.py).
"""

from __future__ import annotations

import json
import ntpath
import os
import time
from pathlib import Path
from typing import Any, Callable, Optional

SCOPE = "window_readonly_live_diag"
# The one-step mode (after the first live run, 2026-12-01): scenario A only, nothing to arrange
# during the session. An approval of one scope never starts the other.
SCOPE_SINGLE = "window_readonly_live_diag_single_a"
# The presence step (prepared 2026-12-02, after the P0e repair 30cb1ba9): one step, nothing to
# arrange. It asks where each browser window IS - on the desktop, minimised, hidden, unknown -
# as the project's own code reads it, and compares that with this module's independent
# reading. What is in front does not matter to it. The project's code must run, so the titles
# mode is in_memory or nothing.
SCOPE_P0E = "window_readonly_live_diag_single_p0e"
STEP_OF_SCOPE = {SCOPE_SINGLE: "A", SCOPE_P0E: "P"}
PRESENCES = ("on_desktop", "minimized", "hidden", "unknown")
TITLE_MODES = ("none", "in_memory")
BROWSER_EXES = ("chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "vivaldi.exe", "opera.exe")
BROWSER_CLASSES = ("Chrome_WidgetWin_1", "MozillaWindowClass")
PYTHON_EXES = ("python.exe", "pythonw.exe")
SHELL_CLASSES = ("Progman", "WorkerW", "Shell_TrayWnd")      # what windows_uia.list_windows leaves out
# A window class is written only when it is one of these (a class name is the program's, not
# the owner's - but nothing a program made up is copied into the record).
KNOWN_CLASSES = BROWSER_CLASSES + ("TkTopLevel", "TkChild", "ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS")
PROJECT_LIST_LIMIT = 160                                      # window_choice reads this many windows
MAX_TOP_LEVEL = 5000
APPROVAL_GOOD_FOR_S = 30 * 60

# What the owner is asked to put in front before each round, and what the round then expects.
ROUNDS: dict[str, dict[str, str]] = {
    "A": {"ask": "put a browser window in front", "expect": "browser_in_front"},
    "B": {"ask": "put ANOTHER browser window in front (leave it when only one is open)", "expect": "other_browser_in_front"},
    "C": {"ask": "click Xiaoyan's own chat panel so it is in front", "expect": "own_in_front"},
    "D": {"ask": "click a window that is neither a browser nor Xiaoyan's (File Explorer)", "expect": "other_in_front"},
}
DEFAULT_TIMING = {"arrange_s": 25.0, "settle_s": 2.0, "observations": 10, "gap_s": 0.5}
# The screen changing while nobody touches it is not what a round expects: the round is kept
# as it was read and the session ends there.
# The one-step mode. The owner has the window in front and hands off BEFORE it starts; the
# session first makes sure of that itself: after `settle_s` at the least, the system must have
# counted no input for `idle_s` in a row. Only then is the baseline taken and a window read.
# Not reached within `ready_within_s`: nothing is read and the session says so.
SINGLE_TIMING = {"settle_s": 3.0, "idle_s": 5.0, "ready_within_s": 30.0, "poll_s": 0.05,
                 "observations": 10, "gap_s": 0.5}
STABILITY = ("front_window_same_in_every_look", "browser_order_same_in_every_look", "identities_same_in_every_look")


class Stop(Exception):
    """The session ends here. `reason` is a short code - never a title, a path or a name."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------------------------------------
# The owner's input, and the other reasons to stop
# ---------------------------------------------------------------------------------------------

class Watch:
    """Hands off from `arm()` on: any keyboard or mouse input counted by Windows after that -
    the owner's or anyone's, since this program sends none - stops the session. No hook is
    installed: the system's own last-input time is read. Also a STOP file in the run folder
    and a deadline nothing may run past."""

    def __init__(self, api, *, stop_file: Optional[Path] = None, deadline: float = 0.0,
                 clock: Callable[[], float] = time.time):
        self.api, self.stop_file, self.deadline, self.clock = api, stop_file, deadline, clock
        self.armed_tick: Optional[int] = None
        self.checks = 0

    def arm(self) -> None:
        self.armed_tick = int(self.api.last_input_tick())

    def disarm(self) -> None:
        self.armed_tick = None

    def check(self) -> None:
        self.checks += 1
        if self.stop_file is not None and self.stop_file.exists():
            raise Stop("stop_file")
        if self.deadline and self.clock() > self.deadline:
            raise Stop("time_budget_exceeded")
        if self.armed_tick is not None and int(self.api.last_input_tick()) != self.armed_tick:
            raise Stop("owner_input")


class Labels:
    """W1, W2 ... for windows and P1, P2 ... for processes, in the order first seen. The
    numbers Windows uses are kept in memory only."""

    def __init__(self):
        self._w: dict[int, str] = {}
        self._p: dict[int, str] = {}

    def window(self, hwnd: int) -> str:
        return self._w.setdefault(int(hwnd), f"W{len(self._w) + 1}")

    def process(self, pid: int) -> str:
        return self._p.setdefault(int(pid), f"P{len(self._p) + 1}")


# ---------------------------------------------------------------------------------------------
# One passive look at the screen
# ---------------------------------------------------------------------------------------------

def _class(name: str) -> str:
    return name if name in KNOWN_CLASSES else "other"


def _base(path: str) -> str:
    return ntpath.basename(str(path or "").replace("/", "\\")).lower()


def kind_of(exe: str) -> str:
    base = _base(exe)
    return "browser" if base in BROWSER_EXES else "python" if base in PYTHON_EXES else "other"


def own_facts(exe: str, project_root: str, has_dir: Callable[[str], bool] = os.path.isdir) -> dict:
    """Two facts about a python window's program, for 「is this 小言's own window」: is it under
    THIS copy's folder (the rule app.desktop.worker.is_xiaoyan_window applies), and does it
    run from the folder of SOME copy of 小言 (a folder up to three levels above the program
    holds app\\orb) - what the copy that owns the window would say of it."""
    path = str(exe or "").replace("/", "\\").lower()
    root = str(project_root or "").replace("/", "\\").lower().rstrip("\\") + "\\"
    folder, in_a_copy = ntpath.dirname(path), False
    for _ in range(3):
        if folder and has_dir(ntpath.join(folder, "app", "orb")):
            in_a_copy = True
            break
        parent = ntpath.dirname(folder)
        if not parent or parent == folder:
            break
        folder = parent
    return {"under_this_copy": bool(path) and path.startswith(root), "runs_from_a_copy_of_xiaoyan": in_a_copy}


def read_once(api, watch: Watch, labels: Labels, *, project_root: str,
              has_dir: Callable[[str], bool] = os.path.isdir) -> dict:
    """{"raw": numbers kept in memory for the comparisons, "seen": what may be written}."""
    watch.check()
    fg = int(api.foreground() or 0)
    if not fg:
        raise Stop("no_foreground_window")
    fg_root = int(api.root(fg) or 0) or fg
    top = [int(h) for h in api.enum_top()]
    if len(top) > MAX_TOP_LEVEL:
        raise Stop("too_many_windows")
    watch.check()
    chain = [int(h) for h in api.chain()]
    rows: list[dict] = []
    for h in top:
        watch.check()
        if not api.visible(h) or int(api.title_len(h) or 0) <= 0:
            continue
        cls = str(api.class_name(h) or "")
        if cls in SHELL_CLASSES:
            continue
        pid = int(api.pid(h) or 0)
        exe = str(api.exe(pid) or "") if pid else ""
        rows.append({"hwnd": h, "pid": pid, "exe": exe.lower(), "class": cls, "kind": kind_of(exe)})
    listed = {r["hwnd"] for r in rows}
    in_chain = [h for h in chain if h in listed]
    identities: dict[int, tuple] = {}
    browsers, pythons = [], []
    for z, r in enumerate(rows):
        if r["kind"] == "other" and r["hwnd"] != fg_root:
            continue
        watch.check()
        h = r["hwnd"]
        created = int(api.created(r["pid"]) or 0) if r["pid"] else 0
        identities[h] = (r["pid"], created, r["exe"])
        ex = int(api.exstyle(h) or 0)
        facts = {"window": labels.window(h), "z": z, "minimised": bool(api.iconic(h)), "cloaked": bool(api.cloaked(h)),
                 "owned": bool(api.owner(h)), "tool": bool(ex & 0x80), "topmost": bool(ex & 0x8),
                 "identity_complete": bool(r["pid"] and created and r["exe"])}
        if r["kind"] == "browser":
            browsers.append({**facts, "program": _base(r["exe"]), "process": labels.process(r["pid"]),
                             "class": _class(r["class"]),
                             "looks_like_a_main_window": r["class"] in BROWSER_CLASSES and not facts["owned"]
                             and not facts["tool"]})
        elif r["kind"] == "python":
            pythons.append({**facts, "program": _base(r["exe"]), "class": _class(r["class"]),
                            **own_facts(r["exe"], project_root, has_dir)})
    front = next((r for r in rows if r["hwnd"] == fg_root), None)
    seen_front = {"window": labels.window(fg_root), "is_its_own_root": fg == fg_root, "listed": front is not None,
                  "kind": front["kind"] if front else "not_listed"}
    return {
        "raw": {"front": fg_root, "front_as_given": fg, "browser_order": [r["hwnd"] for r in rows if r["kind"] == "browser"],
                "identities": identities, "rows": rows},
        "seen": {"front": seen_front, "browsers": browsers, "python_windows": pythons,
                 "counts": {"top_level": len(top), "listed": len(rows), "browser": len(browsers), "python": len(pythons)},
                 "order_same_both_ways": in_chain == [r["hwnd"] for r in rows],
                 "every_listed_window_in_the_chain": listed <= set(chain)},
    }


# ---------------------------------------------------------------------------------------------
# What the project's own code says of the same screen (mode in_memory only)
# ---------------------------------------------------------------------------------------------

class Production:
    """The project's own functions, called as the product calls them. Reads only."""

    def list_windows(self) -> list[dict]:
        from app.desktop.drivers import windows_uia

        return windows_uia.list_windows(max_windows=400)

    def is_main(self, w: dict) -> bool:
        from app.browser import system_browser_discovery as disc

        return bool(disc.is_main_window(w))

    def is_test(self, w: dict) -> bool:
        from app.browser import system_browser_discovery as disc

        return bool(disc._is_test_window(w))  # noqa: SLF001 - the rule under test

    def candidates(self) -> list[dict]:
        from app.browser import window_choice

        return window_choice.candidates()

    def choose(self) -> dict:
        """The whole decision (P0e): the window, how, and what was set aside."""
        from app.browser import window_choice

        return window_choice.decide()

    def browser_windows(self) -> list[dict]:
        from app.browser import window_choice

        return window_choice.browser_windows()

    def survey(self) -> list[dict]:
        """[{"window_handle", "presence"}] of every browser window the project lists."""
        from app.browser import window_choice

        return window_choice.survey()

    def foreground(self) -> Optional[dict]:
        from app.browser import window_choice

        return window_choice._foreground()  # noqa: SLF001

    def own(self, window: Optional[dict]) -> bool:
        from app.browser import window_choice

        return bool(window_choice._own(window))  # noqa: SLF001

    def identity(self, hwnd: str):
        from app.browser import window_identity

        return window_identity.read(hwnd)


def production_view(prod, watch: Watch, labels: Labels, look: dict) -> dict:
    """{"titles": every title read (memory only, for the leak check), "raw": ..., "seen": ...}
    for the same moment as `look` (an independent reading taken just before)."""
    raw = look["raw"]
    watch.check()
    every = prod.list_windows()
    titles = [str(w.get("title") or "") for w in every]
    by_handle = {int(w["window_handle"]): w for w in every if str(w.get("window_handle") or "").isdigit()}
    watch.check()
    cands = prod.candidates()
    titles += [str(w.get("window_title") or "") for w in cands]
    cand_handles = [int(w["window_handle"]) for w in cands]
    watch.check()
    listed_titles = [" ".join(str(w.get("window_title") or "").split()) for w in prod.browser_windows()]
    titles += listed_titles
    placed = [(int(p["window_handle"]), str(p["presence"])) for p in prod.survey()
              if str(p.get("window_handle") or "").isdigit()]
    watch.check()
    pick = prod.choose()
    front = prod.foreground()
    titles.append(str((front or {}).get("title") or ""))
    own = prod.own(front)
    chosen = int((pick.get("window") or {}).get("window_handle") or 0)
    structural = [r["hwnd"] for r in raw["rows"] if r["kind"] == "browser"]
    facts = {b["window"]: b for b in look["seen"]["browsers"]}
    # Where the project says each browser window is, beside where the independent reading
    # puts it. A window the project set aside for that is not 「left out」.
    said = dict(placed)
    presence, mismatches = [], []
    for h, where in placed:
        f = facts.get(labels.window(h))
        expected = expected_presence(f) if f is not None else "not_a_browser_window_in_the_independent_reading"
        row = {"window": labels.window(h), "project": where if where in PRESENCES else "other", "independent": expected}
        presence.append(row)
        if row["project"] != expected:
            mismatches.append({**row, "minimised": bool(f and f["minimised"]), "cloaked": bool(f and f["cloaked"]),
                               "identity_complete": bool(f and f["identity_complete"])})
    set_aside = [{"window": labels.window(h), "presence": where if where in PRESENCES else "other"}
                 for h, where in placed if where != "on_desktop"]
    left_out, taken_in = [], []
    for h in structural:
        label = labels.window(h)
        if h in said and said[h] != "on_desktop":
            continue
        if h not in cand_handles and facts[label]["looks_like_a_main_window"]:
            w = by_handle.get(h)
            if w is None:
                why = "not_in_the_window_list"
            elif not prod.is_main(w):
                why = "title_does_not_end_with_the_browser_name"
            elif prod.is_test(w):
                why = "test_marker_in_title"
            elif every.index(w) >= PROJECT_LIST_LIMIT:
                why = "past_the_list_limit"
            else:
                why = "unknown"
            left_out.append({"window": label, "why": why, "minimised": facts[label]["minimised"],
                             "cloaked": facts[label]["cloaked"]})
    for h in cand_handles:
        f = facts.get(labels.window(h))
        if f is None:
            taken_in.append({"window": labels.window(h), "why": "not_a_browser_window_in_the_independent_reading"})
        elif not f["looks_like_a_main_window"] or f["cloaked"] or f["minimised"]:
            taken_in.append({"window": f["window"], "minimised": f["minimised"], "cloaked": f["cloaked"],
                             "owned": f["owned"], "tool": f["tool"]})
    identities_agree, complete = True, True
    for h in cand_handles:
        watch.check()
        ident = prod.identity(str(h))
        mine = raw["identities"].get(h)
        complete = complete and bool(ident is not None and ident.complete)
        if ident is None or mine is None or (ident.pid, ident.created, ident.exe) != (mine[0], mine[1], mine[2]):
            identities_agree = False
    norm = [" ".join(str(w.get("window_title") or "").split()) for w in cands]
    # The window a copy of 小言 picks when its own panel is in front: the first candidate.
    near = facts.get(labels.window(cand_handles[0])) if cand_handles else None
    on_desktop = [h for h, where in placed if where == "on_desktop"]
    main_windows = [h for h in structural if facts[labels.window(h)]["looks_like_a_main_window"]]
    aside = pick.get("set_aside") or {}
    return {
        "titles": [t for t in titles if t],
        "raw": {"candidates": cand_handles, "chosen": chosen, "how": pick.get("how"), "own": own,
                "front": int((front or {}).get("window_handle") or 0), "placed": placed,
                "lists_exactly_the_main_windows": [h for h, _where in placed] == main_windows},
        "seen": {"candidates": [labels.window(h) for h in cand_handles], "how": pick.get("how"),
                 "chosen": labels.window(chosen) if chosen else None, "count": pick.get("count"),
                 "on_desktop": pick.get("on_desktop"),
                 "set_aside": {k: int(aside.get(k) or 0) for k in ("minimized", "hidden", "unknown")},
                 "presence": presence, "presence_mismatches": mismatches, "browser_windows_set_aside": set_aside,
                 "candidates_are_the_windows_on_the_desktop": cand_handles == on_desktop,
                 "chosen_is_on_the_desktop": (said.get(chosen) == "on_desktop") if chosen else None,
                 "front_is_xiaoyans_own": own,
                 "front_same_as_independent": int((front or {}).get("window_handle") or 0) == raw["front_as_given"],
                 "order_same_as_independent": cand_handles == [h for h in raw["browser_order"] if h in cand_handles],
                 "browser_windows_left_out": left_out, "candidates_worth_a_look": taken_in,
                 "identities_same_as_independent": identities_agree, "identities_complete": complete,
                 "candidates_sharing_a_title": sum(1 for t in norm if t and norm.count(t) > 1),
                 "browser_windows_sharing_a_title": sum(1 for t in listed_titles if t and listed_titles.count(t) > 1),
                 "nearest_candidate": {"window": near["window"], "minimised": near["minimised"],
                                       "cloaked": near["cloaked"]} if near else None},
    }


# ---------------------------------------------------------------------------------------------
# Judging a round
# ---------------------------------------------------------------------------------------------

def _check(name: str, ok: Optional[bool], note: str = "") -> dict:
    return {"check": name, "ok": ok, **({"note": note} if note else {})}


def expected_presence(facts: dict) -> str:
    """Where the independent reading puts a browser window, in the project's four words -
    written here from the criteria (P0e), not taken from the project's code: minimised is
    minimised whatever else; hidden by the system is hidden; an identity that is not complete
    is unknown; otherwise it is on the desktop. (This module lists only visible windows and
    does not read a window's size, so 「not visible」 and 「no size」 never come from here.)"""
    if facts["minimised"]:
        return "minimized"
    if facts["cloaked"]:
        return "hidden"
    if not facts["identity_complete"]:
        return "unknown"
    return "on_desktop"


def expected_choice(order: list[tuple[int, str]], front: int, own: bool) -> tuple[str, int]:
    """(how, the window chosen or 0) by the P0e criteria, from the windows front first with
    where each is - this module's own statement of the rule (E1-E5), beside the project's."""
    usable = [h for h, where in order if where == "on_desktop"]
    if not order:
        return "none", 0
    if not usable:
        return ("unverifiable" if any(where == "unknown" for _h, where in order) else "not_on_desktop"), 0
    if len(order) == 1:
        return "only", usable[0]
    if front in usable:
        return "foreground", front
    if own:
        for h, where in order:
            if where == "on_desktop":
                return "behind_own", h
            if where == "unknown":
                return "unverifiable", 0
    return "ambiguous", 0


def presence_checks(looks: list[dict], views: list[dict]) -> list[dict]:
    """What the project's reading of where each browser window is must agree with (P0e)."""
    out: list[dict] = []
    v0 = views[0]
    out.append(_check("project_presence_same_in_every_look", all(v["raw"]["placed"] == v0["raw"]["placed"] for v in views)))
    out.append(_check("project_presence_same_as_independent", not any(v["seen"]["presence_mismatches"] for v in views),
                      "minimised <-> minimized, hidden by the system <-> hidden, identity not complete <-> unknown"))
    out.append(_check("project_reads_no_window_as_unknown",
                      not any(p["project"] in ("unknown", "other") for v in views for p in v["seen"]["presence"]),
                      "unknown for a window that is plainly there would leave the browser unusable"))
    out.append(_check("project_candidates_are_the_windows_on_the_desktop",
                      all(v["seen"]["candidates_are_the_windows_on_the_desktop"] for v in views)))
    out.append(_check("project_choice_is_on_the_desktop",
                      None if not v0["raw"]["chosen"] else all(v["seen"]["chosen_is_on_the_desktop"] for v in views)))
    if all(v["raw"]["lists_exactly_the_main_windows"] for v in views):
        follows = all(expected_choice(v["raw"]["placed"], look["raw"]["front"], v["raw"]["own"])
                      == (v["raw"]["how"], v["raw"]["chosen"]) for look, v in zip(looks, views))
        out.append(_check("project_choice_follows_the_rules", follows,
                          "the rule as this module states it, from where the PROJECT says each window is and "
                          "whether the project takes the window in front for its own"))
    else:
        out.append(_check("project_choice_follows_the_rules", None,
                          "the project does not list exactly the browser main windows read independently"))
    return out


def judge_round(key: str, looks: list[dict], views: list[dict], earlier: dict[str, dict]) -> list[dict]:
    """`ok`: True / False / None (does not apply). Every check is about what was read; none
    of them changes what the next round does."""
    out: list[dict] = []
    raws = [x["raw"] for x in looks]
    first = raws[0]
    out.append(_check("front_window_same_in_every_look", all(r["front"] == first["front"] for r in raws)))
    out.append(_check("browser_order_same_in_every_look", all(r["browser_order"] == first["browser_order"] for r in raws)))
    same_identity = all(r["identities"].get(h) == ident for r in raws for h, ident in first["identities"].items()
                        if h in r["identities"])
    out.append(_check("identities_same_in_every_look", same_identity))
    out.append(_check("identities_complete", all(all(i) for r in raws for i in r["identities"].values())))
    out.append(_check("order_same_both_ways", all(x["seen"]["order_same_both_ways"] for x in looks)))
    front_row = next((r for r in first["rows"] if r["hwnd"] == first["front"]), None)
    kind = front_row["kind"] if front_row else "not_listed"
    expect = ROUNDS[key]["expect"] if key in ROUNDS else "anything_in_front"
    n_browsers = len(first["browser_order"])
    if expect == "browser_in_front":
        out.append(_check("front_is_a_browser_window", kind == "browser"))
    elif expect == "other_browser_in_front":
        before = (earlier.get("A") or {}).get("front")
        if n_browsers < 2 or before is None:
            out.append(_check("front_is_another_browser_window", None, "fewer than two browser windows, or round A not done"))
        else:
            out.append(_check("front_is_another_browser_window", kind == "browser" and first["front"] != before
                              and before in first["browser_order"]))
    elif expect == "own_in_front":
        py = next((p for p in looks[0]["seen"]["python_windows"]
                   if p["window"] == looks[0]["seen"]["front"]["window"]), None)
        out.append(_check("front_is_a_python_window", kind == "python"))
        out.append(_check("front_runs_from_a_copy_of_xiaoyan", bool(py and py["runs_from_a_copy_of_xiaoyan"])))
        out.append(_check("front_is_under_this_copy", bool(py and py["under_this_copy"]),
                          "False is expected when the panel belongs to the INSTALLED copy and this check runs from the development folder"))
    elif expect == "other_in_front":
        out.append(_check("front_is_neither_browser_nor_python", kind == "other"))
    for h, ident in first["identities"].items():
        was = (earlier.get("_identities") or {}).get(h)
        if was is not None and was != ident:
            out.append(_check("identities_same_as_in_earlier_rounds", False))
            break
    else:
        out.append(_check("identities_same_as_in_earlier_rounds", True if earlier.get("_identities") else None))
    if not views:
        return out
    v0 = views[0]
    out.append(_check("choice_same_in_every_look", all((v["raw"]["how"], v["raw"]["chosen"]) == (v0["raw"]["how"], v0["raw"]["chosen"])
                                                       for v in views)))
    for name in ("front_same_as_independent", "order_same_as_independent", "identities_same_as_independent",
                 "identities_complete"):
        out.append(_check("project_" + name, all(v["seen"][name] for v in views)))
    out.append(_check("project_leaves_out_no_browser_window", not any(v["seen"]["browser_windows_left_out"] for v in views),
                      "a window set aside as minimised, hidden or unknown is not counted here"))
    out.append(_check("project_candidates_all_plain_visible_main_windows", not any(v["seen"]["candidates_worth_a_look"] for v in views)))
    out += presence_checks(looks, views)
    if key == "P":
        return out
    n, how, chosen = len(v0["raw"]["candidates"]), v0["raw"]["how"], v0["raw"]["chosen"]
    total = int(v0["seen"].get("count") or 0)
    if expect in ("browser_in_front", "other_browser_in_front"):
        ok = None if (expect == "other_browser_in_front" and n < 2) else \
            (how in ("only", "foreground") and chosen == first["front"])
        out.append(_check("project_chooses_the_window_in_front", ok))
    elif expect == "own_in_front":
        out.append(_check("project_knows_its_own_window", v0["raw"]["own"],
                          "False is expected for the INSTALLED copy's panel when run from the development folder"))
        near = v0["seen"].get("nearest_candidate")
        out.append(_check("browser_window_nearest_the_front_can_be_seen",
                          None if not near else not (near["minimised"] or near["cloaked"]),
                          "the window a copy of Xiaoyan chooses when its own panel is in front"))
        want = v0["raw"]["candidates"][0] if n else 0
        out.append(_check("project_chooses_the_browser_window_nearest_the_front",
                          None if n == 0 or not v0["raw"]["own"] else (how in ("only", "behind_own") and chosen == want)))
    elif expect == "other_in_front":
        out.append(_check("project_chooses_none_when_several",
                          None if total < 2 else how in ("ambiguous", "not_on_desktop", "unverifiable") and not chosen))
        if total == 1:
            out.append(_check("project_chooses_the_only_window", how == "only" if n == 1 else not chosen,
                              "the only browser window is chosen only when it is on the desktop"))
    return out


# ---------------------------------------------------------------------------------------------
# The record: nothing private in it
# ---------------------------------------------------------------------------------------------

def _could_be_told_apart(title: str) -> bool:
    """A title long or unusual enough that finding it in the record means it leaked: any
    title with a character outside plain ASCII (three characters or more), or eight or more
    characters. Everything the record holds is plain ASCII made of this module's own words,
    so a short plain word (a window titled "python") proves nothing either way."""
    t = title.strip()
    return len(t) >= 8 or (len(t) >= 3 and any(ord(ch) > 127 for ch in t))


def leaks(text: str, *, titles: list[str], paths: list[str]) -> list[str]:
    """Kinds of private text found in what is about to be written ([] = none): a window
    title, a program's folder. The record is built from labels, yes / no facts, counts and
    this module's own words; this is the net under that."""
    low = text.lower()
    found = []
    if any(_could_be_told_apart(t) and t.strip().lower() in low for t in titles):
        found.append("window_title")
    folders = {ntpath.dirname(p).lower() for p in paths if p}
    if any(len(f) > 3 and (f in low or json.dumps(f)[1:-1] in low) for f in folders):
        found.append("program_folder")
    return found


def write_record(path: Path, record: dict, *, titles: list[str], paths: list[str]) -> None:
    text = json.dumps(record, ensure_ascii=False, indent=1)
    found = leaks(text, titles=titles, paths=paths)
    if found:
        raise Stop("private_text_in_record:" + "+".join(found))
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------------------------
# The session
# ---------------------------------------------------------------------------------------------

def run_session(api, *, rounds: list[str], titles: str, out_dir: Path, project_root: str,
                prod: Optional[Production] = None, timing: Optional[dict] = None,
                sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.time,
                signal: Callable[[str], None] = lambda _what: None,
                has_dir: Callable[[str], bool] = os.path.isdir) -> dict:
    """Run the rounds in order and return the record (also saved after every round)."""
    if titles not in TITLE_MODES:
        raise ValueError(titles)
    if not rounds or any(r not in ROUNDS for r in rounds) or len(set(rounds)) != len(rounds):
        raise ValueError("rounds")
    t = {**DEFAULT_TIMING, **(timing or {})}
    per_round = t["arrange_s"] + t["settle_s"] + t["observations"] * t["gap_s"] + 10.0
    started = clock()
    watch = Watch(api, stop_file=Path(out_dir) / "STOP", deadline=started + len(rounds) * per_round + 15.0, clock=clock)
    labels = Labels()
    prod = (prod or Production()) if titles == "in_memory" else None
    record: dict[str, Any] = {"scope": SCOPE, "titles": titles, "rounds_planned": list(rounds), "timing": t,
                              "started_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
                              "rounds": {}, "ended": "running", "inputs_sent": 0, "windows_changed": 0}
    all_titles: list[str] = []
    all_paths: list[str] = []
    earlier: dict[str, Any] = {"_identities": {}}
    target = Path(out_dir) / "record.json"

    def save() -> None:
        write_record(target, record, titles=all_titles, paths=all_paths)

    def wait(seconds: float, *, hands_off: bool) -> None:
        end = clock() + seconds
        while clock() < end:
            if hands_off:
                watch.check()
            elif watch.stop_file is not None and watch.stop_file.exists():
                raise Stop("stop_file")
            sleep(min(0.05, max(0.0, end - clock())))

    now = "start"
    try:
        for key in rounds:
            now = f"round_{key}_arrange"
            signal(f"arrange:{key}")
            wait(t["arrange_s"], hands_off=False)          # the owner arranges: nothing is read
            now = f"round_{key}_hands_off"
            signal(f"hands_off:{key}")
            watch.arm()
            wait(t["settle_s"], hands_off=True)
            looks, views = [], []
            for i in range(int(t["observations"])):
                look = read_once(api, watch, labels, project_root=project_root, has_dir=has_dir)
                all_paths += [r["exe"] for r in look["raw"]["rows"]]
                looks.append(look)
                if prod is not None:
                    view = production_view(prod, watch, labels, look)
                    all_titles += view["titles"]
                    views.append(view)
                if i + 1 < int(t["observations"]):
                    wait(t["gap_s"], hands_off=True)
            watch.check()
            watch.disarm()
            signal(f"done:{key}")
            checks = judge_round(key, looks, views, earlier)
            record["rounds"][key] = {
                "expected": ROUNDS[key]["expect"], "looks": len(looks), "first_look": looks[0]["seen"],
                "last_look": looks[-1]["seen"],
                "project": {"first_look": views[0]["seen"], "last_look": views[-1]["seen"]} if views else None,
                "checks": checks, "all_ok": all(c["ok"] is not False for c in checks)}
            earlier[key] = {"front": looks[0]["raw"]["front"]}
            earlier["_identities"].update(looks[0]["raw"]["identities"])
            save()
            if any(c["ok"] is False and c["check"] in STABILITY for c in checks):
                raise Stop("screen_changed_while_hands_off")
        record["ended"] = "completed"
    except Stop as stop:
        watch.disarm()
        record["ended"], record["stopped"] = "stopped", {"reason": stop.reason, "during": now}
        signal("stopped")
    except Exception as exc:  # noqa: BLE001 - anything unexpected ends the session; nothing is retried
        watch.disarm()
        record["ended"], record["stopped"] = "stopped", {"reason": "unexpected:" + type(exc).__name__, "during": now}
        signal("stopped")
    record["seconds"] = round(clock() - started, 1)
    record["input_checks"] = watch.checks
    record["calls_to_windows"] = dict(getattr(api, "calls", {}) or {})
    try:
        save()
    except Stop as stop:
        # Never write what failed the check: only that it failed.
        record = {"scope": SCOPE, "ended": "stopped", "stopped": {"reason": stop.reason, "during": "saving"}}
        target.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    return record


# ---------------------------------------------------------------------------------------------
# The one-step session: scenario A only
# ---------------------------------------------------------------------------------------------

def wait_until_idle(api, *, settle_s: float, idle_s: float, within_s: float, poll_s: float,
                    sleep: Callable[[float], None], clock: Callable[[], float],
                    stop_file: Optional[Path] = None) -> dict:
    """Wait until the system has counted no keyboard or mouse input for `idle_s` in a row, and
    at least `settle_s` have passed. {"ready", "waited_s", "inputs_seen", "baseline"}.

    Input while waiting is expected (a hand leaving the mouse): it is counted and starts the
    quiet period over - never ignored, never a reason to read a window. `baseline` is the
    last-input time at the last look of the quiet period: the observation is watched against
    exactly that value, so an input in the instant between this wait and the first read is
    seen by the first check. Only the last-input time is read here; no window."""
    start = clock()
    last = int(api.last_input_tick())
    quiet_since, seen = start, 0
    while True:
        if stop_file is not None and stop_file.exists():
            raise Stop("stop_file")
        now = clock()
        tick = int(api.last_input_tick())
        if tick != last:
            last, quiet_since, seen = tick, now, seen + 1
        if now - start >= settle_s and now - quiet_since >= idle_s:
            return {"ready": True, "waited_s": round(now - start, 1), "inputs_seen": seen, "baseline": last}
        if now - start >= within_s:
            return {"ready": False, "waited_s": round(now - start, 1), "inputs_seen": seen, "baseline": last}
        sleep(poll_s)


def run_single(api, *, titles: str, out_dir: Path, project_root: str, prod: Optional[Production] = None,
               timing: Optional[dict] = None, sleep: Callable[[float], None] = time.sleep,
               clock: Callable[[], float] = time.time, signal: Callable[[str], None] = lambda _what: None,
               has_dir: Callable[[str], bool] = os.path.isdir, step: str = "A") -> dict:
    """ONE step and nothing else: no arranging during the session, no second step, no second
    try. Step A: a browser window in front. Step P (P0e): where each browser window is, as
    the project reads it, beside the independent reading - whatever is in front.
    Readiness first (`wait_until_idle`); not established -> no window is read. Then the
    looks, each watched: the first input counted after the baseline ends the session at once.
    Looks finished before that are kept as they were read and marked partial; the look under
    way is thrown away."""
    if titles not in TITLE_MODES or step not in ("A", "P"):
        raise ValueError((titles, step))
    if step == "P" and titles != "in_memory":
        raise ValueError("the presence step compares the project's own reading: titles must be in_memory")
    scope = SCOPE_P0E if step == "P" else SCOPE_SINGLE
    t = {**SINGLE_TIMING, **(timing or {})}
    started = clock()
    planned = int(t["observations"])
    watch = Watch(api, stop_file=Path(out_dir) / "STOP", clock=clock,
                  deadline=started + t["ready_within_s"] + planned * (t["gap_s"] + 2.0) + 20.0)
    labels = Labels()
    prod = (prod or Production()) if titles == "in_memory" else None
    record: dict[str, Any] = {"scope": scope, "step": step, "titles": titles, "timing": t,
                              "started_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
                              "readiness": None, "observation": None, "ended": "running",
                              "inputs_sent": 0, "windows_changed": 0, "retries": 0}
    all_titles: list[str] = []
    all_paths: list[str] = []
    looks: list[dict] = []
    views: list[dict] = []
    now = "readiness"
    try:
        signal("ready_check")
        ready = wait_until_idle(api, settle_s=t["settle_s"], idle_s=t["idle_s"], within_s=t["ready_within_s"],
                                poll_s=t["poll_s"], sleep=sleep, clock=clock, stop_file=watch.stop_file)
        record["readiness"] = {"established": ready["ready"], "waited_s": ready["waited_s"],
                               "inputs_seen_while_waiting": ready["inputs_seen"]}
        if not ready["ready"]:
            record["ended"] = "not_ready"
            record["stopped"] = {"reason": "readiness_not_established", "during": "readiness"}
            signal("not_ready")
        else:
            now = "observation"
            watch.armed_tick = ready["baseline"]            # watched from the quiet period's own last look
            signal("observing")
            for i in range(planned):
                look = read_once(api, watch, labels, project_root=project_root, has_dir=has_dir)
                all_paths += [r["exe"] for r in look["raw"]["rows"]]
                view = None
                if prod is not None:
                    view = production_view(prod, watch, labels, look)
                    all_titles += view["titles"]
                watch.check()                               # the look counts only if no input came during it
                looks.append(look)
                if view is not None:
                    views.append(view)
                if i + 1 < planned:
                    end = clock() + t["gap_s"]
                    while clock() < end:
                        watch.check()
                        sleep(min(t["poll_s"], max(0.0, end - clock())))
            watch.check()
            watch.disarm()
            record["ended"] = "completed"
            signal("done:" + step)
    except Stop as stop:
        watch.disarm()
        record["ended"], record["stopped"] = "stopped", {"reason": stop.reason, "during": now}
        signal("stopped")
    except Exception as exc:  # noqa: BLE001 - anything unexpected ends the session; nothing is retried
        watch.disarm()
        record["ended"], record["stopped"] = "stopped", {"reason": "unexpected:" + type(exc).__name__, "during": now}
        signal("stopped")
    if looks:
        checks = judge_round(step, looks, views, {"_identities": {}})
        record["observation"] = {
            "expected": ROUNDS[step]["expect"] if step in ROUNDS else "anything_in_front",
            "looks": len(looks), "looks_planned": planned,
            "partial": len(looks) < planned, "first_look": looks[0]["seen"], "last_look": looks[-1]["seen"],
            "project": {"first_look": views[0]["seen"], "last_look": views[-1]["seen"]} if views else None,
            "checks": checks, "all_ok": all(c["ok"] is not False for c in checks)}
    record["seconds"] = round(clock() - started, 1)
    record["input_checks"] = watch.checks
    record["calls_to_windows"] = dict(getattr(api, "calls", {}) or {})
    target = Path(out_dir) / "record.json"
    try:
        write_record(target, record, titles=all_titles, paths=all_paths)
    except Stop as stop:
        record = {"scope": scope, "step": step, "ended": "stopped",
                  "stopped": {"reason": stop.reason, "during": "saving"}}
        target.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    return record


# ---------------------------------------------------------------------------------------------
# The one-time approval
# ---------------------------------------------------------------------------------------------

def grant(run_dir: Path, owner_words: str, *, titles: str, rounds: list[str], single: bool = False,
          presence: bool = False, clock: Callable[[], float] = time.time) -> None:
    """Write down ONE approval the owner gave, in their words. Refuses to replace one.
    `single`: the one-step mode - scenario A and nothing else. `presence`: the P0e presence
    step - step P and nothing else, titles in memory."""
    if not str(owner_words or "").strip():
        raise ValueError("an approval carries the owner's own words")
    if presence:
        if single or list(rounds) != ["P"] or titles != "in_memory":
            raise ValueError("the presence step is step P only, with titles in_memory")
    elif titles not in TITLE_MODES or not rounds or any(r not in ROUNDS for r in rounds):
        raise ValueError("options")
    if single and list(rounds) != ["A"]:
        raise ValueError("the one-step mode is scenario A only")
    f = Path(run_dir) / "approval.json"
    if f.exists():
        raise FileExistsError("this run folder already has an approval")
    Path(run_dir).mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"scope": SCOPE_P0E if presence else SCOPE_SINGLE if single else SCOPE,
                             "owner_words": str(owner_words).strip(), "titles": titles,
                             "rounds": list(rounds), "granted_at": clock(), "state": "unused"},
                            ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")


def take_approval(run_dir: Path, *, clock: Callable[[], float] = time.time) -> dict:
    """The approval of this run folder, used up now; or Stop. Used once, whatever happens next."""
    f = Path(run_dir) / "approval.json"
    if not f.exists():
        raise Stop("not_approved")
    rec = json.loads(f.read_text(encoding="utf-8"))
    if rec.get("scope") not in (SCOPE, SCOPE_SINGLE, SCOPE_P0E):
        raise Stop("approval_for_something_else")
    if rec.get("scope") == SCOPE_SINGLE and list(rec.get("rounds") or []) != ["A"]:
        raise Stop("approval_for_something_else")
    if rec.get("scope") == SCOPE_P0E and (list(rec.get("rounds") or []) != ["P"] or rec.get("titles") != "in_memory"):
        raise Stop("approval_for_something_else")
    if rec.get("scope") == SCOPE and any(r not in ROUNDS for r in (rec.get("rounds") or ["?"])):
        raise Stop("approval_for_something_else")
    if rec.get("state") != "unused":
        raise Stop("approval_already_used")
    if clock() - float(rec.get("granted_at") or 0) > APPROVAL_GOOD_FOR_S:
        raise Stop("approval_too_old")
    if (Path(run_dir) / "record.json").exists():
        raise Stop("this_folder_already_ran")
    rec["state"], rec["used_at"] = "used", clock()
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    os.replace(tmp, f)
    return rec


# ---------------------------------------------------------------------------------------------
# The real machine. Every method reads; none acts. Built only by an approved run.
# ---------------------------------------------------------------------------------------------

class Win32:
    """Windows through ctypes, each function with its exact signature. `calls` counts every
    call by name - the record says exactly what was asked of Windows."""

    READS = ("GetForegroundWindow", "GetAncestor", "EnumWindows", "GetTopWindow", "GetWindow", "IsWindowVisible",
             "IsIconic", "GetClassNameW", "GetWindowTextLengthW", "GetWindowThreadProcessId", "GetWindowLongW",
             "GetLastInputInfo")

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self._c, self._wt = ctypes, wintypes
        self.calls: dict[str, int] = {}
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        d = ctypes.WinDLL("dwmapi", use_last_error=True)
        H, B, D, I = wintypes.HWND, wintypes.BOOL, wintypes.DWORD, ctypes.c_int
        self._enum_proc = ctypes.WINFUNCTYPE(B, H, wintypes.LPARAM)

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", D)]

        self._lii = LASTINPUTINFO
        sig = {
            "GetForegroundWindow": (u, H, []), "GetAncestor": (u, H, [H, wintypes.UINT]),
            "EnumWindows": (u, B, [self._enum_proc, wintypes.LPARAM]), "GetTopWindow": (u, H, [H]),
            "GetWindow": (u, H, [H, wintypes.UINT]), "IsWindowVisible": (u, B, [H]), "IsIconic": (u, B, [H]),
            "GetClassNameW": (u, I, [H, wintypes.LPWSTR, I]), "GetWindowTextLengthW": (u, I, [H]),
            "GetWindowThreadProcessId": (u, D, [H, ctypes.POINTER(D)]), "GetWindowLongW": (u, ctypes.c_long, [H, I]),
            "GetLastInputInfo": (u, B, [ctypes.POINTER(LASTINPUTINFO)]),
            "OpenProcess": (k, wintypes.HANDLE, [D, B, D]), "CloseHandle": (k, B, [wintypes.HANDLE]),
            "QueryFullProcessImageNameW": (k, B, [wintypes.HANDLE, D, wintypes.LPWSTR, ctypes.POINTER(D)]),
            "GetProcessTimes": (k, B, [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4),
            "DwmGetWindowAttribute": (d, ctypes.c_long, [H, D, ctypes.POINTER(D), D]),
        }
        self._f = {}
        for name, (lib, res, args) in sig.items():
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = res, args
            self._f[name] = fn

    def _call(self, name: str, *args):
        self.calls[name] = self.calls.get(name, 0) + 1
        return self._f[name](*args)

    def foreground(self) -> int:
        return int(self._call("GetForegroundWindow") or 0)

    def root(self, hwnd: int) -> int:
        return int(self._call("GetAncestor", hwnd, 2) or 0)                     # GA_ROOT

    def enum_top(self) -> list[int]:
        found: list[int] = []

        def each(hwnd, _l):
            found.append(int(hwnd or 0))
            return len(found) <= MAX_TOP_LEVEL

        self._call("EnumWindows", self._enum_proc(each), 0)
        return found

    def chain(self) -> list[int]:
        out, h = [], self._call("GetTopWindow", None)
        while h and len(out) <= MAX_TOP_LEVEL * 2:
            out.append(int(h))
            h = self._call("GetWindow", h, 2)                                    # GW_HWNDNEXT
        return out

    def visible(self, hwnd: int) -> bool:
        return bool(self._call("IsWindowVisible", hwnd))

    def iconic(self, hwnd: int) -> bool:
        return bool(self._call("IsIconic", hwnd))

    def cloaked(self, hwnd: int) -> bool:
        value = self._wt.DWORD(0)
        hr = self._call("DwmGetWindowAttribute", hwnd, 14, self._c.byref(value), self._c.sizeof(value))   # DWMWA_CLOAKED
        return hr == 0 and value.value != 0

    def owner(self, hwnd: int) -> int:
        return int(self._call("GetWindow", hwnd, 4) or 0)                        # GW_OWNER

    def exstyle(self, hwnd: int) -> int:
        return int(self._call("GetWindowLongW", hwnd, -20)) & 0xFFFFFFFF         # GWL_EXSTYLE

    def class_name(self, hwnd: int) -> str:
        buf = self._c.create_unicode_buffer(256)
        self._call("GetClassNameW", hwnd, buf, 256)
        return buf.value

    def title_len(self, hwnd: int) -> int:
        return int(self._call("GetWindowTextLengthW", hwnd) or 0)                # the length, never the text

    def pid(self, hwnd: int) -> int:
        pid = self._wt.DWORD(0)
        self._call("GetWindowThreadProcessId", hwnd, self._c.byref(pid))
        return int(pid.value)

    def _process(self, pid: int):
        return self._call("OpenProcess", 0x1000, False, int(pid))                # query limited information only

    def exe(self, pid: int) -> str:
        h = self._process(pid)
        if not h:
            return ""
        try:
            size = self._wt.DWORD(1024)
            buf = self._c.create_unicode_buffer(1024)
            return buf.value if self._call("QueryFullProcessImageNameW", h, 0, buf, self._c.byref(size)) else ""
        finally:
            self._call("CloseHandle", h)

    def created(self, pid: int) -> int:
        h = self._process(pid)
        if not h:
            return 0
        try:
            made, gone, kern, user = (self._wt.FILETIME() for _ in range(4))
            if not self._call("GetProcessTimes", h, self._c.byref(made), self._c.byref(gone),
                              self._c.byref(kern), self._c.byref(user)):
                return 0
            return (int(made.dwHighDateTime) << 32) | int(made.dwLowDateTime)
        finally:
            self._call("CloseHandle", h)

    def last_input_tick(self) -> int:
        info = self._lii()
        info.cbSize = self._c.sizeof(self._lii)
        if not self._call("GetLastInputInfo", self._c.byref(info)):
            raise Stop("last_input_time_unreadable")
        return int(info.dwTime)
