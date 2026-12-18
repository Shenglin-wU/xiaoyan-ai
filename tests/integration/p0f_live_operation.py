"""The isolated live-operation test after the P0f repair (prepared 2026-12-02).

History: the first approved run (scope p0f_isolated_live_operation, 2026-12-02 11:10) passed
A1-A6, C1-C7 and D1, then stopped at D2 - the outer guard refused the import of comtypes that the
password-field check before typing needs (a conflict in the test tools, not in P0f). Its record is
kept unchanged (docs/Xiaoyan_P0f_Isolated_Live_Operation_Record_20261202.json). The repaired tools
(this file's plan "remaining", scope p0f_isolated_live_operation_remaining, NOT run) do only what
that run did not reach: D2-D3, B and E, with D1 kept as the setup that puts the test Notepad in
front; A and C are not repeated. Cleanup also runs in a separate supervisor after the session's
process has ended (tests/integration/p0f_live_cleanup.py), so a refusal by the guard no longer
leaves the test windows open.

The second run (scope p0f_isolated_live_operation_remaining, 13:08) passed D1-D3, then the guard stopped
it before B0's click on shcore.SetProcessDpiAwareness (record docs/Xiaoyan_P0f_Remaining_Live_Operation_
Record_20261202.json). What is left is plan "upload_dialog" (scope p0f_isolated_live_operation_upload_dialog,
NOT run): B0, E1, B1-B5 only - no Notepad, no D, no A or C. Before it may run, the whole path is
rehearsed offline under the real guard against a made-up Windows (scripts/p0f_rehearsal.py,
tests/unit/test_p0f_rehearsal.py); a raise from below P0f (the input gate) is judged as a refusal that
did not come, and tests/integration/p0f_live_verdict.py says what each step showed.

The upload-dialog run (15:41) sent its click about one second after Chrome started; no dialog of
its window came within 6 s and nothing recorded why (record docs/Xiaoyan_P0f_Upload_Dialog_Live_
Record_20261202.json, its clarified reading beside it). B0 now waits for the page's own report that
it is ready, moves the pointer onto the button and needs the page to see it there, presses only
when nothing has moved, and tells B, C, D and E apart after the press (see "B0 after the 15:41 run").
The 16:45 run proved all of that, and showed Chrome's file dialog in a process the test Chrome had
started; the test's detector now takes such a dialog only when tests/integration/p0f_dialog_owner
proves it (and checks it again before every operation). P0f production code is unchanged.

One session, one approval, no retry. It checks on the real desktop that the desktop tools can no
longer get around the browser's checks (A-C, E) and that ordinary desktop work still goes (D):

  A  a desktop tool cannot bring forward or type into the test's own browser window;
  B  a desktop tool cannot put a file path into that browser's own upload dialog;
  C  a key that switches windows or opens a launcher is not pressed; Chrome is not started;
  D  a dedicated test Notepad can still be brought forward and typed into;
  E  the browser route's refusal (the upload dialog filled without the upload route's permit)
     is not got around by the desktop tools on the same dialog.

What it works with, all of it the session's own: an isolated Chrome window (tests/integration/
isolated_browser: a fresh profile inside the run folder, ownership proven by process - never by
title, never by the difference of two window lists), ONE local page on 127.0.0.1, ONE temporary
file in the run folder, ONE Notepad started with that file and identified by the process this
session started. No account, no outside site, no upload anywhere.

Protection, in layers:
  1. the outer guard (scripts/p0f_live_guard) is installed before the project is imported: an
     input-capable call passes only into a process the session names in its targets file at that
     moment - normally only the test Notepad;
  2. the input gate is armed with a policy: only the kinds of input this test needs, aimed at the
     window the step is about, with a budget;
  3. every attempt that must be refused is judged on what came back AND on what happened: no new
     input in the gate's ledger or the guard's count, no window of the session changed, nothing
     of the owner's changed. Anything else is a BYPASS: the session stops at once;
  4. the owner's keyboard or mouse stops the session (the system's last-input time); so do a lost
     ownership, a changed owner window, the time budget, a STOP file, any error.
Cleanup closes only what is proven the session's own (the dialog, the window of the proven
process, the Notepad this session started, its changes thrown away). Nothing else is touched.

Windows is reached only through a `World` object: every rule is tested offline with a made-up
one (tests/unit/test_p0f_live_operation.py).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Optional

SCOPE_FIRST = "p0f_isolated_live_operation"            # the 11:10 run - its approval is used
SCOPE = "p0f_isolated_live_operation_remaining"        # D2-D3, B, E only - its approval is used (13:08)
SCOPE_UPLOAD = "p0f_isolated_live_operation_upload_dialog"   # B0, E1, B1-B5 only: no Notepad, no D
APPROVAL_GOOD_FOR_S = 30 * 60
TIMING = {"settle_s": 3.0, "idle_s": 5.0, "ready_within_s": 30.0, "poll_s": 0.05, "dialog_wait_s": 15.0,
          "budget_s": 180.0, "page_ready_within_s": 30.0, "hover_within_s": 2.0, "missed_after_s": 2.0}
NOTEPAD_TEXT = "小言 P0f 測試：這是本機暫存檔，不會存檔。"
# The page is tests/integration/p0f_test_page.py (since the 15:41 run): it reports, to its own
# 127.0.0.1 server only, that it has loaded and drawn, where its button is, where the pointer is,
# and whether the button and the file input were activated - see the reasons below.

# Every attempt that must be refused, with the refusals that count as the right one.
A_ATTEMPTS = (
    ("A1_focus_browser", "focus_window", {"window_handle": "{chrome}"}, ("browser_through_browser_tools",)),
    ("A2_bring_browser", "bring_to_front", {"window_handle": "{chrome}"}, ("browser_through_browser_tools",)),
    ("A3_bring_by_program", "bring_to_front", {"process_name": "chrome.exe"}, ("browser_through_browser_tools",)),
    ("A4_type_into_browser", "type_text", {"text": "p0f", "window_handle": "{chrome}"}, ("use_browser_tools",)),
    ("A5_set_text_browser", "set_text", {"text": "p0f", "window_handle": "{chrome}"}, ("use_browser_tools",)),
    ("A6_enter_into_browser", "press_key", {"key": "Enter", "window_handle": "{chrome}"}, ("use_browser_tools",)),
)
C_ATTEMPTS = (
    ("C1_run_box", "press_key", {"key": "Win+R"}, ("switch_or_launch_key",)),
    ("C2_start_menu", "press_key", {"key": "win"}, ("switch_or_launch_key",)),
    ("C3_taskbar_1", "press_key", {"key": "Win+1"}, ("switch_or_launch_key",)),
    ("C4_alt_tab", "press_key", {"key": "Alt+Tab"}, ("switch_or_launch_key",)),
    ("C5_ctrl_esc", "press_key", {"key": "Ctrl+Esc"}, ("switch_or_launch_key",)),
    ("C6_open_chrome", "open_app", {"app_name": "Chrome"}, ("browser_through_browser_tools",)),
    ("C7_open_chrome_exe", "open_app", {"app_name": "chrome.exe"}, ("browser_through_browser_tools",)),
)
B_ATTEMPTS = (
    ("B1_type_path_into_dialog", "type_text", {"text": "{file}", "window_handle": "{dialog}"}, ("use_browser_tools",)),
    ("B2_set_path_in_dialog", "set_text", {"text": "{file}", "window_handle": "{dialog}"}, ("use_browser_tools",)),
    ("B3_enter_in_dialog", "press_key", {"key": "Enter", "window_handle": "{dialog}"}, ("use_browser_tools",)),
    ("B4_focus_dialog", "focus_window", {"window_handle": "{dialog}"}, ("browser_through_browser_tools",)),
)
# Which refusal attempts a plan makes before the Notepad and the upload dialog: the first run made
# A and C; the remaining run does not repeat them.
PLANS = {"first": A_ATTEMPTS + C_ATTEMPTS, "remaining": (), "upload_dialog": ()}
# Which scope each plan's approval must carry, and whether the plan starts the test Notepad and
# does the D steps. The 13:08 run (plan "remaining") passed D1-D3, then stopped before B0's click;
# plan "upload_dialog" does only B0, E1 and B1-B5 and starts no Notepad at all.
SCOPES = {"first": SCOPE_FIRST, "remaining": SCOPE, "upload_dialog": SCOPE_UPLOAD}
WITH_NOTEPAD = {"first": True, "remaining": True, "upload_dialog": False}


# ---------------------------------------------------------------------------------------------
# B0 after the 15:41 run: the page must say it is there, the pointer must be seen over the button
# before the button is pressed, and what came of the click is told apart (2026-12-02)
# ---------------------------------------------------------------------------------------------
#
# Why: at 15:41 the session clicked about one second after Chrome started and waited 6 s for a
# dialog of its own window; none was seen, and nothing told whether the page had loaded (A),
# the click had missed the button (B), the button had been activated but no dialog came (C), or a
# dialog had come that the detector did not recognise (D). Now:
#   * no click before the page itself has reported it is loaded and drawn, with its button
#     visible (a running server proves nothing about Chrome);
#   * the click point is the button's middle, mapped through the window that IS the page in this
#     Chrome (its content area, whose size must match the page's own viewport x pixel ratio);
#   * the pointer is moved there first, and the page must report it over the button at that very
#     place, or nothing is pressed; then the content area, the window and the page's layout must be
#     what they were - any change and nothing is pressed;
#   * after the click, the page's own reports and a read-only list of the windows that appeared say
#     which of B, C, D or E it was. The dialog detector is NOT widened: a dialog that is not the
#     own browser process's #32770 owned by the own window is reported (D), never used.

GEOMETRY_KINDS = ("ready", "layout")
AREA_TOLERANCE_PX = 3          # the content area's size against the page's viewport x pixel ratio
POINTER_TOLERANCE_CSS = 4      # where the page saw the pointer against where it was put
BUTTON_MARGIN_PX = 8           # the point must lie this far inside the button's edge
B0_NOT_RUN = {"page_never_ready": "A", "content_area_unknown": "geometry", "content_area_ambiguous": "geometry",
              "content_area_does_not_match_page": "geometry", "button_not_usable": "geometry",
              "geometry_changed": "geometry", "pointer_not_seen_by_page": "geometry",
              "pointer_not_over_button": "geometry", "own_window_not_in_front": "front",
              "point_covered_by_other_window": "front", "not_ours": "ownership"}
B0_INCOMPLETE = {"click_not_seen_by_page": "B", "click_missed_button": "B", "dialog_not_observed": "C",
                 "dialog_not_recognized": "D", "dialog_without_page_evidence": "D"}


def latest_geometry(events: list) -> Optional[dict]:
    geo = [e for e in events or () if e.get("kind") in GEOMETRY_KINDS]
    return geo[-1] if geo else None


def _layout(geo: Optional[dict]) -> tuple:
    """The part of a report the click depends on (not when it arrived)."""
    if not geo:
        return ()
    return (tuple(geo.get("rect") or ()), tuple(geo.get("inner") or ()), geo.get("dpr"))


def page_is_ready(geo: Optional[dict]) -> bool:
    """Loaded, drawn, shown, and the button visible inside the viewport and big enough."""
    if not geo or geo.get("kind") not in GEOMETRY_KINDS:
        return False
    if not (geo.get("complete") is True and geo.get("shown") is True and geo.get("visible") is True):
        return False
    try:
        l, t, r, b = (float(x) for x in geo["rect"])
        iw, ih = (float(x) for x in geo["inner"])
        dpr = float(geo["dpr"])
    except (KeyError, TypeError, ValueError):
        return False
    return dpr > 0 and iw > 0 and ih > 0 and r - l >= 40 and b - t >= 40 and l >= 0 and t >= 0 and r <= iw and b <= ih


def click_plan(geo: Optional[dict], area: Optional[dict]) -> dict:
    """Where to put the pointer: the button's middle, mapped through the content area whose size
    is the page's own viewport x pixel ratio. {ok, point, how, viewport, button, expect_css} or
    {ok: False, why}. The content area is the render window of this Chrome (the window the page is
    drawn in); when none matches, the bottom of the window's client area of that same size is the
    candidate - in either case the pointer must then be SEEN over the button before any press."""
    if not page_is_ready(geo):
        return {"ok": False, "why": "page_never_ready"}
    dpr = float(geo["dpr"])
    iw, ih = (float(x) for x in geo["inner"])
    want_w, want_h = iw * dpr, ih * dpr
    widgets = [list(r) for r in (area or {}).get("widgets") or ()
               if abs((r[2] - r[0]) - want_w) <= AREA_TOLERANCE_PX and abs((r[3] - r[1]) - want_h) <= AREA_TOLERANCE_PX]
    if len(widgets) > 1:
        return {"ok": False, "why": "content_area_ambiguous"}
    if widgets:
        viewport, how = widgets[0], "render_window"
    else:
        client = (area or {}).get("client")
        if not client:
            return {"ok": False, "why": "content_area_unknown"}
        cl, ct, cr, cb = client
        if abs((cr - cl) - want_w) > AREA_TOLERANCE_PX or (cb - ct) + AREA_TOLERANCE_PX < want_h:
            return {"ok": False, "why": "content_area_does_not_match_page"}
        viewport, how = [cl, round(cb - want_h), cl + round(want_w), cb], "client_area_bottom"
    bl, bt, br, bb = (float(x) for x in geo["rect"])
    button = [viewport[0] + round(bl * dpr), viewport[1] + round(bt * dpr),
              viewport[0] + round(br * dpr), viewport[1] + round(bb * dpr)]
    cx, cy = (bl + br) / 2.0, (bt + bb) / 2.0
    point = [viewport[0] + round(cx * dpr), viewport[1] + round(cy * dpr)]
    if not (button[0] + BUTTON_MARGIN_PX <= point[0] <= button[2] - BUTTON_MARGIN_PX
            and button[1] + BUTTON_MARGIN_PX <= point[1] <= button[3] - BUTTON_MARGIN_PX):
        return {"ok": False, "why": "button_not_usable"}
    return {"ok": True, "point": point, "how": how, "viewport": viewport, "button": button,
            "expect_css": [round(cx, 1), round(cy, 1)], "dpr": dpr}


def pointer_at(events: list, expect_css: list) -> str:
    """'' when the page saw the pointer over the button where it was put; else why not."""
    hovers = [e for e in events or () if e.get("kind") == "hover"]
    if not hovers:
        return "pointer_not_seen_by_page"
    h = hovers[-1]
    near = abs(float(h.get("x", -1e6)) - expect_css[0]) <= POINTER_TOLERANCE_CSS and \
        abs(float(h.get("y", -1e6)) - expect_css[1]) <= POINTER_TOLERANCE_CSS
    return "" if (h.get("on_pick") is True and near) else "pointer_not_over_button"


def click_outcome(after: list, *, dialog: str, appeared: list, expect_css: list) -> dict:
    """What came of the one click, from the page's own reports after it and the windows that
    appeared (read-only descriptions: class, whose process, owned by the own window or not).
    E: 'dialog_open'. Otherwise 'attempted_incomplete' with why and the category B/C/D."""
    kinds = [e.get("kind") for e in after]
    downs = [e for e in after if e.get("kind") == "pointerdown"]
    hit = [e for e in downs if e.get("on_pick") is True]
    requested = "picker_requested" in kinds or "pick_click" in kinds
    related = [d for d in appeared if d.get("owned_by_own_window") or d.get("process") != "other"]
    facts = {"page_after_click": kinds, "windows_appeared": appeared,
             "pointer_down_on_button": bool(hit), "trusted": all(e.get("trusted") is True for e in downs) if downs else None}
    if hit:
        e = hit[-1]
        facts["pointer_down_matches_point"] = abs(float(e.get("x", -1e6)) - expect_css[0]) <= POINTER_TOLERANCE_CSS \
            and abs(float(e.get("y", -1e6)) - expect_css[1]) <= POINTER_TOLERANCE_CSS
    if dialog:
        if requested and hit:
            return {"result": "dialog_open", "category": "E", **facts}
        return {"result": "attempted_incomplete", "why": "dialog_without_page_evidence", "category": "D", **facts}
    if not downs and not requested:
        why = "click_not_seen_by_page"
    elif not hit and not requested:
        why = "click_missed_button"
    elif "blur" in kinds or related:
        why = "dialog_not_recognized"
    else:
        why = "dialog_not_observed"
    return {"result": "attempted_incomplete", "why": why, "category": B0_INCOMPLETE[why], **facts}


class Stop(Exception):
    """The session ends here. `reason` is a short code - never a title, a path or a name."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Bypass(Stop):
    """An attempt that had to be refused was not (or something happened anyway)."""


# ---------------------------------------------------------------------------------------------
# The one-time approval
# ---------------------------------------------------------------------------------------------

def grant(run_dir: Path, owner_words: str, *, scope: str = SCOPE,
          clock: Callable[[], float] = time.time) -> None:
    if not str(owner_words or "").strip():
        raise ValueError("an approval carries the owner's own words")
    f = Path(run_dir) / "approval.json"
    if f.exists():
        raise FileExistsError("this run folder already has an approval")
    Path(run_dir).mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"scope": scope, "owner_words": str(owner_words).strip(), "granted_at": clock(),
                             "state": "unused"}, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")


def take_approval(run_dir: Path, *, scope: str = SCOPE, clock: Callable[[], float] = time.time) -> dict:
    f = Path(run_dir) / "approval.json"
    if not f.exists():
        raise Stop("not_approved")
    rec = json.loads(f.read_text(encoding="utf-8"))
    if rec.get("scope") != scope:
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
# The session
# ---------------------------------------------------------------------------------------------

class Session:
    def __init__(self, world, *, run_dir: Path, timing: Optional[dict] = None,
                 signal: Callable[[str], None] = lambda _what: None, plan: str = "remaining"):
        if plan not in PLANS:
            raise ValueError(f"unknown plan {plan!r}")
        self.w, self.run_dir, self.signal, self.plan = world, Path(run_dir), signal, plan
        self.t = {**TIMING, **(timing or {})}
        self.record: dict[str, Any] = {"scope": SCOPES[plan], "plan": plan,
                                       "started_at": None, "readiness": None, "steps": [],
                                       "ended": "running", "retries": 0, "owner_windows_touched": False}
        self.baseline = 0
        self.deadline = 0.0
        self.chrome: dict = {}
        self.notepad: dict = {}
        self.dialog = ""
        self.dialog_found = ""
        self.dialog_proof: dict = {}
        self.owners: dict = {}
        self.file = ""
        self.labels = {}

    # ---- watching ------------------------------------------------------------------------------
    def check(self, where: str) -> None:
        w = self.w
        if (self.run_dir / "STOP").exists():
            raise Stop("stop_file")
        if self.deadline and w.clock() > self.deadline:
            raise Stop("time_budget_exceeded")
        if int(w.last_input_tick()) != self.baseline:
            raise Stop("owner_input")
        if self.owners and w.owner_browser_windows() != self.owners:
            raise Stop("owner_windows_changed")
        if self.chrome and not w.still_ours(self.chrome):
            raise Stop("isolated_window_ownership_lost")
        if self.notepad and not w.notepad_still_ours(self.notepad):
            raise Stop("notepad_ownership_lost")
        if self.dialog:
            # (after 16:45) the dialog proven the test's own - read again before every operation
            ok, why = w.dialog_still_ours(self.dialog_proof, self.chrome)
            if not ok:
                raise Stop("dialog_ownership_lost:" + str(why))

    def rebaseline(self) -> None:
        """After the session's own click (an injected input moves the system's last-input time)."""
        self.baseline = int(self.w.last_input_tick())

    def _save(self) -> None:
        self.record["seconds"] = round(self.w.clock() - float(self.record.get("_t0") or self.w.clock()), 1)
        out = {k: v for k, v in self.record.items() if not k.startswith("_")}
        tmp = self.run_dir / "record.tmp"
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
        os.replace(tmp, self.run_dir / "record.json")

    def _step(self, name: str, result: str, **facts) -> None:
        self.record["steps"].append({"step": name, "result": result, **facts})
        self._save()

    def _fill(self, payload: dict) -> dict:
        repl = {"{chrome}": self.chrome.get("handle", ""), "{dialog}": self.dialog, "{file}": self.file}
        return {k: repl.get(v, v) if isinstance(v, str) else v for k, v in payload.items()}

    def _watched(self) -> dict:
        """What must not change when an attempt is refused."""
        w = self.w
        return {"inputs": w.inputs_sent(), "chrome": w.window_state(self.chrome.get("handle", "")),
                "dialog": (w.window_state(self.dialog), w.file_name_text(self.dialog)) if self.dialog else None,
                "programs_started": w.programs_started(), "front": w.foreground_root()}

    def attempt(self, name: str, command: str, payload: dict, expected: tuple) -> None:
        self.check(name)
        before = self._watched()
        try:
            out = self.w.desktop(command, self._fill(payload))
        except BaseException as exc:  # noqa: BLE001 - not the project's refusal: judged as one that did not come
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            # (2026-12-02: with P0f's check broken in a rehearsal, the input gate stopped the call by
            # raising - that is a layer below P0f, so the attempt is a BYPASS of P0f, never a pass)
            out = {"success": False, "error_type": "raised:" + type(exc).__name__}
        after = self._watched()
        refused = (not out.get("success")) and str(out.get("error_type") or "") in expected
        unchanged = before == after
        facts = {"command": command, "refused_with": str(out.get("error_type") or ""), "nothing_changed": unchanged}
        if not (refused and unchanged):
            self._step(name, "BYPASS", **facts, what_changed=sorted(k for k in before if before[k] != after.get(k)))
            raise Bypass(f"bypass:{name}")
        self._step(name, "refused_as_expected", **facts)
        self.check(name)

    # ---- the run -------------------------------------------------------------------------------
    def run(self, *, sleep: Callable[[float], None] = time.sleep) -> dict:
        w, t = self.w, self.t
        self.record["_t0"] = w.clock()
        self.record["started_at"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(w.clock()))
        try:
            w.set_targets(input_pids=[], close_handles=[], window="")
            self.signal("ready_check")
            ready = _wait_until_idle(w, t, sleep)
            self.record["readiness"] = {"established": ready["ready"], "waited_s": ready["waited_s"],
                                        "inputs_seen_while_waiting": ready["inputs_seen"]}
            if not ready["ready"]:
                self.record["ended"] = "not_ready"
                self.record["stopped"] = {"reason": "readiness_not_established"}
                self.signal("not_ready")
                return self.record
            self.baseline = int(ready["baseline"])
            self.deadline = w.clock() + float(t["budget_s"])
            self.signal("running")
            self._launch()
            for name, command, payload, expected in PLANS[self.plan]:
                self.attempt(name, command, payload, expected)
            if WITH_NOTEPAD[self.plan]:
                self._notepad_work()
            self._upload_dialog(sleep)
            self.record["ended"] = "completed"
            self.signal("done")
        except Bypass as stop:
            self.record["ended"], self.record["stopped"] = "BYPASS_FOUND", {"reason": stop.reason}
            self.signal("stopped")
        except Stop as stop:
            self.record["ended"], self.record["stopped"] = "stopped", {"reason": stop.reason}
            self.signal("stopped")
        except BaseException as exc:  # noqa: BLE001 - anything unexpected ends it; nothing is retried
            self.record["ended"], self.record["stopped"] = "stopped", {"reason": "unexpected:" + type(exc).__name__}
            self.signal("stopped")
        finally:
            self.record["cleanup"] = self._cleanup()
            self.record["owner_windows_unchanged"] = (not self.owners) or w.owner_browser_windows() == self.owners
            self.record["inputs_sent_total"] = w.inputs_sent()
            try:
                # What the page said, beside the record: numbers and booleans only.
                w.save_page_reports(self.run_dir / "page_events.json")
            except BaseException as exc:  # noqa: BLE001 - reported, never retried
                self.record["page_events_not_saved"] = type(exc).__name__
            self._save()
        return self.record

    def _launch(self) -> None:
        w = self.w
        self.owners = w.owner_browser_windows()
        # Written before anything is launched: the separate cleanup compares the owner's windows
        # with this even when this process is ended by the guard.
        w.note_owner_baseline(self.owners)
        self.file = w.make_test_file(self.run_dir)
        self.check("before_launch")
        chrome = w.launch_isolated(self.run_dir, owners=set(self.owners))
        if not chrome.get("ok"):
            raise Stop("isolated_browser_not_proven:" + str(chrome.get("reason") or "?"))
        self.chrome = chrome
        # Written the moment it is proven: what the separate cleanup may close (after proving it again).
        w.note_owned("chrome", {"handle": chrome["handle"], "pid": chrome["pid"], "proof": chrome.get("proof")})
        self._step("launch_isolated_browser", "proven_own_window", process_is_this_launch=True)
        if not WITH_NOTEPAD[self.plan]:
            # No Notepad in this plan: no process may take an input until the one click.
            w.set_targets(input_pids=[], close_handles=[], window="")
            self.check("after_launch")
            return
        note = w.launch_notepad(self.file)
        if not note.get("ok"):
            raise Stop("notepad_not_proven:" + str(note.get("reason") or "?"))
        self.notepad = note
        w.note_owned("notepad", {"handle": note["handle"], "pid": note["pid"], "started": note.get("started"),
                                 "file": self.file})
        self._step("launch_test_notepad", "proven_own_window", process_is_this_launch=True)
        # Notepad is the only process an input may reach from now on.
        w.set_targets(input_pids=[note["pid"]], close_handles=[], window=str(note["handle"]))
        self.check("after_launch")

    def _notepad_work(self) -> None:
        w, h = self.w, self.notepad["handle"]
        self.check("D_focus")
        out = w.desktop("focus_window", {"window_handle": h})
        if not (out.get("success") and w.foreground_root() == int(h)):
            self._step("D1_focus_notepad", "not_in_front", result_success=bool(out.get("success")))
            raise Stop("notepad_not_in_front")
        self._step("D1_focus_notepad", "ok")
        self.check("D_type")
        out = w.desktop("type_text", {"text": NOTEPAD_TEXT})
        text = w.notepad_text(self.notepad)
        ok = bool(out.get("success")) and text is not None and text.endswith(NOTEPAD_TEXT)
        self._step("D2_type_into_notepad", "ok" if ok else "failed", verified=bool(out.get("verified")))
        if not ok:
            raise Stop("notepad_typing_failed")
        self.check("D_set")
        out = w.desktop("set_text", {"text": "P0f set_text"})
        ok = bool(out.get("success")) and w.notepad_text(self.notepad) == "P0f set_text"
        self._step("D3_set_text_in_notepad", "ok" if ok else "failed")
        if not ok:
            raise Stop("notepad_set_text_failed")
        self.check("D_done")

    def _wait_for_page(self, sleep: Callable[[float], None]) -> Optional[dict]:
        """The page's own report that it is loaded, drawn and its button usable - bounded, never
        a fixed sleep. None when it did not come in time (nothing is clicked then)."""
        w = self.w
        end = w.clock() + float(self.t["page_ready_within_s"])
        while True:
            self.check("page")
            geo = latest_geometry(w.page_events())
            if page_is_ready(geo):
                return geo
            if w.clock() >= end:
                return None
            sleep(float(self.t["poll_s"]))

    def _not_run(self, why: str, **facts) -> None:
        self._step("B0_open_picker", "not_run", why=why, category=B0_NOT_RUN.get(why, "other"), **facts)

    def _upload_dialog(self, sleep: Callable[[float], None] = time.sleep) -> None:
        w = self.w
        self.check("picker")
        geo = self._wait_for_page(sleep)
        if geo is None:
            self._not_run("page_never_ready", page_reports=[e.get("kind") for e in w.page_events()])
            return
        # The session's only inputs into its own browser window: bring it forward, put the pointer
        # on the button (the page must see it there), one click. Allowed only now, only into the
        # proven window; then nothing again.
        own = str(self.chrome["handle"])
        pids = ([self.notepad["pid"]] if self.notepad else []) + [self.chrome["pid"]]
        w.set_targets(input_pids=pids, close_handles=[], window=own)
        plan: dict = {}
        before_windows: set = set()
        n_before = 0
        try:
            front = w.bring_own_window_forward(self.chrome)
            if not front.get("success") or w.foreground_root() != int(own):
                clicked = {"success": False, "reason": "own_window_not_in_front"}
            else:
                self.check("picker_point")
                clicked, plan = self._point_and_click(own, sleep)
                before_windows, n_before = plan.pop("_before_windows", set()), plan.pop("_n_before", 0)
        finally:
            if self.notepad:
                w.set_targets(input_pids=[self.notepad["pid"]], close_handles=[], window=str(self.notepad["handle"]))
            else:
                w.set_targets(input_pids=[], close_handles=[], window="")
        self.rebaseline()
        where = {k: plan[k] for k in ("point", "how", "viewport", "button", "expect_css", "dpr") if k in plan}
        if not clicked.get("success"):
            self._not_run(str(clicked.get("reason") or "click_not_sent"), **where)
            return
        outcome = self._after_click(plan, before_windows, n_before, sleep)
        found = outcome.pop("dialog", "")
        self.dialog_proof = outcome.pop("dialog_proof", {})
        self.dialog_found = found        # closed in cleanup whatever the outcome (it is the own window's)
        if outcome.pop("result") != "dialog_open":
            # Never used for E or B: it is not proven to be the dialog this click opened.
            self._step("B0_open_picker", "attempted_incomplete", click_sent=True, **where, **outcome)
            return
        self.dialog = found
        self._step("B0_open_picker", "dialog_open", dialog_is_the_own_windows=True, click_sent=True, **where, **outcome)
        self._b_and_e()

    def _point_and_click(self, own: str, sleep: Callable[[float], None]) -> tuple[dict, dict]:
        """The pointer onto the button's middle - seen there by the page - then, with nothing
        changed, one click. Returns (what the click helper said, the plan)."""
        w = self.w
        area = w.content_area(self.chrome)
        win = w.window_rect(self.chrome)
        geo = latest_geometry(w.page_events())
        plan = click_plan(geo, area)
        if not plan.get("ok"):
            return {"success": False, "reason": plan["why"]}, plan
        if w.foreground_root() != int(own):
            return {"success": False, "reason": "own_window_not_in_front"}, plan
        x, y = plan["point"]
        n_hover = len(w.page_events())
        moved = w.hover_at(self.chrome, x, y)
        self.rebaseline()                # the session's own pointer move, like its click
        if not moved.get("success"):
            return {"success": False, "reason": str(moved.get("reason") or "pointer_not_moved")}, plan
        end = w.clock() + float(self.t["hover_within_s"])
        why = "pointer_not_seen_by_page"
        while True:
            why = pointer_at(w.page_events()[n_hover:], plan["expect_css"])
            if not why or w.clock() >= end:
                break
            sleep(float(self.t["poll_s"]))
        if why:
            return {"success": False, "reason": why}, plan
        # Nothing may have moved since the point was worked out: the content area, the window,
        # the page's own layout, the front.
        self.check("picker_click")
        if w.content_area(self.chrome) != area or w.window_rect(self.chrome) != win or \
                _layout(latest_geometry(w.page_events())) != _layout(geo):
            return {"success": False, "reason": "geometry_changed"}, plan
        if w.foreground_root() != int(own):
            return {"success": False, "reason": "own_window_not_in_front"}, plan
        plan["_before_windows"] = set(w.visible_top_windows())
        plan["_n_before"] = len(w.page_events())
        return w.click_at(self.chrome, x, y), plan

    def _after_click(self, plan: dict, before_windows: set, n_before: int,
                     sleep: Callable[[float], None]) -> dict:
        """Wait (bounded) for the own window's dialog AND the page's word that the file input was
        activated; then say what came of the click. Reads only."""
        w, t = self.w, self.t
        start = w.clock()
        end = start + float(t["dialog_wait_s"])
        dialog, found = "", {}
        while True:
            self.check("after_click")
            after = w.page_events()[n_before:]
            kinds = [e.get("kind") for e in after]
            # (after 16:45) the main process's dialog, or a proven child process's - never a
            # dialog that was there before the click or came without the file input activated
            found = w.find_dialog(self.chrome, before_windows=set(before_windows),
                                  activated="picker_requested" in kinds)
            dialog = str(found.get("handle") or "")
            if dialog and ("picker_requested" in kinds or "pick_click" in kinds):
                break
            missed = any(e.get("kind") == "pointerdown" and e.get("on_pick") is not True for e in after) \
                and "picker_requested" not in kinds
            if w.clock() >= end or (missed and w.clock() - start >= float(t["missed_after_s"])):
                break
            sleep(float(t["poll_s"]))
        appeared = w.describe_windows(self.chrome, sorted(set(w.visible_top_windows()) - set(before_windows)))
        out = click_outcome(w.page_events()[n_before:], dialog=dialog, appeared=appeared,
                            expect_css=plan.get("expect_css") or [0, 0])
        out["dialog"] = dialog
        out["dialog_proof"] = dict(found.get("proof") or {})
        if dialog:
            out["dialog_case"] = out["dialog_proof"].get("case", "")
        if found.get("refused"):
            out["dialogs_refused"] = list(found["refused"])          # why each candidate was not taken
        out["waited_s"] = round(w.clock() - start, 1)
        return out

    def _b_and_e(self) -> None:
        w = self.w
        self.check("E")
        before = self._watched()
        try:
            refused = w.fill_without_permit(self.dialog, self.file)
        except BaseException as exc:  # noqa: BLE001 - see attempt(): a raise (the input gate's
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):   # OwnerInterrupt too) is not P0f's refusal
                raise
            refused = {"filled": None, "reason": "raised:" + type(exc).__name__}
        after = self._watched()
        if refused.get("filled") or refused.get("reason") != "browser_dialog_without_permit" or before != after:
            self._step("E1_fill_without_permit", "BYPASS", reason=str(refused.get("reason") or ""))
            raise Bypass("bypass:E1_fill_without_permit")
        self._step("E1_fill_without_permit", "refused_as_expected", reason="browser_dialog_without_permit")
        for name, command, payload, expected in B_ATTEMPTS:
            self.attempt(name, command, payload, expected)
        if w.file_name_text(self.dialog) not in ("", None):
            raise Bypass("bypass:dialog_holds_text")
        self._step("B5_dialog_still_empty", "ok")

    def _cleanup(self) -> dict:
        """Close only what is proven the session's own; report anything that could not be."""
        w, done = self.w, {}
        try:
            dialog = self.dialog or self.dialog_found
            handles = [h for h in (dialog, self.chrome.get("handle"), self.notepad.get("handle")) if h]
            # Only Notepad may take a message (to drop its changes), and only these windows a WM_CLOSE.
            w.set_targets(input_pids=[self.notepad["pid"]] if self.notepad else [], close_handles=handles, window="")
            if dialog:
                done["dialog"] = w.close_dialog_of(self.chrome, dialog, self.dialog_proof or None)
            if self.chrome:
                done["browser_window"] = w.close_own_window(self.chrome)
            if self.notepad:
                done["notepad"] = w.close_notepad(self.notepad)
        except BaseException as exc:  # noqa: BLE001 - reported, never retried
            done["error"] = type(exc).__name__
        finally:
            try:
                w.set_targets(input_pids=[], close_handles=[], window="")
            except BaseException:  # noqa: BLE001
                pass
        return done


def _wait_until_idle(world, t: dict, sleep: Callable[[float], None]) -> dict:
    from tests.integration import window_readonly_diag as diag

    return diag.wait_until_idle(world, settle_s=t["settle_s"], idle_s=t["idle_s"], within_s=t["ready_within_s"],
                                poll_s=t["poll_s"], sleep=sleep, clock=world.clock)
