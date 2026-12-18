"""The P0f live session's cleanup, run as a SEPARATE process after the session ends (repair, 2026-12-02).

The first live run (11:10) showed why: the outer guard ends the session's process the moment it
refuses a call, so the session's own cleanup never ran and its Chrome and Notepad stayed open
until they were closed by hand. Now the launcher always starts this supervisor once the session
has ended - normally, by a refusal, by a crash, or after the launcher's own time limit.

What it knows comes only from what the session wrote the moment each program was proven its own
(owned.json) and from the owner's browser windows it read before launching anything
(owner_baseline.json). It never searches by title.

For each test program it checks, again and immediately before acting:
  * the isolated Chrome: its window's process is the very process launched (pid, creation time,
    program file, the run's own profile on the command line, not a helper) -
    tests/integration/isolated_browser.still_ours on a fresh window identity;
  * the test Notepad: same pid, same creation time, System32\\notepad.exe, the run's test file on
    its command line, and the window still belongs to it.
Then it only asks the windows to close, as their own close button does (a file dialog of that
Chrome first; Notepad told first that its text need not be saved). It never sends input, never
brings anything forward, never ends a process. A window whose ownership cannot be shown again is
left as it is and listed for the owner to look at; so is any process of the run still running
afterwards.

Then it compares the owner's browser windows with the baseline, and says plainly when that
comparison cannot be complete. The result is cleanup.json; `completed` is true only when every
test window is gone and nothing is left for manual review.

Run under the outer guard in `cleanup` mode (scripts/p0f_live_cleanup.py): even a mistake here can
only ask a Chrome or Notepad started after this run began to close.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Optional

OWNED = "owned.json"
OWNER_BASELINE = "owner_baseline.json"
RESULT = "cleanup.json"
CLOSE_WAIT_S = 8.0
LEFTOVER_WAIT_S = 10.0


# ---- what the session writes (atomically) the moment something is proven its own ----------------

def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def note_owned(run_dir: Path, kind: str, entry: dict) -> None:
    """Add one proven program to owned.json (kind: chrome | notepad)."""
    f = Path(run_dir) / OWNED
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    data[kind] = dict(entry)
    _write_json(f, data)


def note_owner_baseline(run_dir: Path, windows: dict, at: float) -> None:
    """The owner's browser windows before anything was launched: handle -> {pid, started, state}."""
    _write_json(Path(run_dir) / OWNER_BASELINE, {"taken_at": float(at), "windows": windows})


def _read(path: Path) -> Optional[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - missing or damaged: not known
        return None
    return data if isinstance(data, dict) else None


# ---- the comparison of the owner's windows ------------------------------------------------------

def compare_owner_windows(baseline: Optional[dict], now: Optional[dict]) -> dict:
    """complete=True only when both readings exist. `changed`: same handle, other process or
    another state; `gone` / `new`: handles in one reading only."""
    if baseline is None:
        return {"complete": False, "why_incomplete": "no_baseline_recorded", "unchanged": None}
    if now is None:
        return {"complete": False, "why_incomplete": "owner_windows_not_readable_now", "unchanged": None}
    before, after = baseline.get("windows") or {}, now
    changed = sorted(h for h in before if h in after and (
        int(before[h].get("pid") or 0) != int(after[h].get("pid") or 0)
        or abs(float(before[h].get("started") or 0) - float(after[h].get("started") or 0)) > 0.001
        or list(before[h].get("state") or []) != list(after[h].get("state") or [])))
    gone = sorted(h for h in before if h not in after)
    new = sorted(h for h in after if h not in before)
    return {"complete": True, "why_incomplete": "", "unchanged": not (changed or gone or new),
            "changed": changed, "gone": gone, "new": new, "count_before": len(before), "count_now": len(after)}


# ---- the supervisor -----------------------------------------------------------------------------

class Cleanup:
    """`world` reads and closes (scripts/p0f_live_cleanup.CleanupWorld; a fake in the tests)."""

    def __init__(self, world: Any, run_dir: Path, *, test_exit: Optional[int] = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.w, self.run_dir, self.sleep = world, Path(run_dir), sleep
        self.record: dict = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "test_exit": test_exit,
                             "closed": {}, "manual_review": [], "steps": []}

    def _step(self, what: str, result: str, **facts) -> None:
        self.record["steps"].append({"step": what, "result": result, **facts})

    def _review(self, what: str, why: str) -> None:
        self.record["manual_review"].append({"what": what, "why": why})

    def _wait_gone(self, handle: str) -> bool:
        end = self.w.clock() + CLOSE_WAIT_S
        while self.w.clock() < end:
            if not self.w.window_exists(handle):
                return True
            self.sleep(0.2)
        return not self.w.window_exists(handle)

    def run(self) -> dict:
        try:
            owned = _read(self.run_dir / OWNED)
            self.record["owned_known"] = owned is not None
            owned = owned or {}
            self.w.set_targets(input_pids=[], close_handles=[])     # nothing may be touched yet
            chrome, notepad = owned.get("chrome"), owned.get("notepad")
            if not chrome and owned.get("chrome_pending"):
                # The session ended after starting Chrome but before proving its window: find that
                # Chrome by the launch note (its fresh profile, started after the note), proven the
                # same way the session proves it - or leave it.
                found = self.w.find_pending_chrome(owned["chrome_pending"])
                if found.get("handle"):
                    chrome = found
                    self._step("browser_window", "found_by_launch_note")
                elif found.get("why") not in ("no_window",):
                    self._review("browser_window", "launch_note_not_matched:" + str(found.get("why")))
            if chrome:
                self._close_chrome(chrome)
            if notepad:
                self._close_notepad(notepad)
            self.w.set_targets(input_pids=[], close_handles=[])
            # Chrome's helpers end shortly after its window; anything of the run still there after
            # that is named for the owner, never ended here.
            end = self.w.clock() + LEFTOVER_WAIT_S
            left = self.w.run_processes_left()
            while left and self.w.clock() < end:
                self.sleep(0.5)
                left = self.w.run_processes_left()
            self.record["run_processes_left"] = len(left)
            if left:
                self._review("run_processes", f"{len(left)}_still_running")
        except Exception as exc:  # noqa: BLE001 - reported, never retried
            self.record["error"] = type(exc).__name__
            self._review("cleanup", "error:" + type(exc).__name__)
        finally:
            try:
                self.w.set_targets(input_pids=[], close_handles=[])
            except Exception:  # noqa: BLE001
                pass
            owned_pids = {int(v.get("pid") or 0) for v in (_read(self.run_dir / OWNED) or {}).values()
                          if isinstance(v, dict)}
            try:
                now = self.w.owner_browser_windows(exclude=owned_pids)
            except Exception:  # noqa: BLE001
                now = None
            self.record["owner_windows"] = compare_owner_windows(_read(self.run_dir / OWNER_BASELINE), now)
            closes = list(self.record["closed"].values())
            self.record["completed"] = (not self.record["manual_review"] and "error" not in self.record
                                        and all(c in ("closed", "already_gone") for c in closes))
            _write_json(self.run_dir / RESULT, self.record)
        return self.record

    def _close_chrome(self, chrome: dict) -> None:
        handle = str(chrome.get("handle") or "")
        if not handle or not self.w.window_exists(handle):
            self.record["closed"]["browser_window"] = "already_gone"
            self._step("browser_window", "already_gone")
            return
        ok, why = self.w.chrome_still_ours(chrome)
        if not ok:
            self.record["closed"]["browser_window"] = "left_for_review"
            self._review("browser_window", "ownership_not_shown:" + why)
            return
        for dialog in self.w.dialogs_of(chrome):
            ok, why = self.w.chrome_still_ours(chrome)          # again, right before acting
            if ok:
                # (after 16:45) the main process's dialog or a proven child process's
                ok, why = self.w.dialog_proven(dialog, chrome)
            if not ok:
                self._review("file_dialog", "ownership_not_shown:" + str(why))
                continue
            self.w.set_targets(input_pids=[], close_handles=[dialog])
            self.w.post_close(dialog)
            self._step("file_dialog", "closed" if self._wait_gone(dialog) else "still_open")
        ok, why = self.w.chrome_still_ours(chrome)
        if not ok:
            self.record["closed"]["browser_window"] = "left_for_review"
            self._review("browser_window", "ownership_not_shown:" + why)
            return
        self.w.set_targets(input_pids=[], close_handles=[handle])
        self.w.post_close(handle)
        result = "closed" if self._wait_gone(handle) else "still_open"
        self.record["closed"]["browser_window"] = result
        self._step("browser_window", result)
        if result != "closed":
            self._review("browser_window", "did_not_close")

    def _close_notepad(self, note: dict) -> None:
        handle = str(note.get("handle") or "")
        if not handle or not self.w.window_exists(handle):
            self.record["closed"]["notepad"] = "already_gone"
            self._step("notepad", "already_gone")
            return
        ok, why = self.w.notepad_still_ours(note)
        if not ok:
            self.record["closed"]["notepad"] = "left_for_review"
            self._review("notepad", "ownership_not_shown:" + why)
            return
        self.w.set_targets(input_pids=[int(note["pid"])], close_handles=[handle])
        self.w.drop_notepad_changes(note)
        ok, why = self.w.notepad_still_ours(note)               # again, right before the close
        if not ok:
            self.record["closed"]["notepad"] = "left_for_review"
            self._review("notepad", "ownership_not_shown:" + why)
            return
        self.w.post_close(handle)
        result = "closed" if self._wait_gone(handle) else "still_open"
        self.record["closed"]["notepad"] = result
        self._step("notepad", result)
        if result != "closed":
            self._review("notepad", "did_not_close")
