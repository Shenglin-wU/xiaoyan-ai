"""The P0f live session's separate cleanup supervisor - its entry and the real `CleanupWorld`
(repair, 2026-12-02, NOT run).

    selfcheck   offline, under the guard in `dry` mode: imports what cleanup imports; touches nothing.
    run         after a session has ended (any way), under the guard in `cleanup` mode: closes only
                the test windows proven again to be the session's own, records the owner's windows
                against the baseline, writes cleanup.json (tests/integration/p0f_live_cleanup.Cleanup).

Started only by scripts/p0f_live_operation_launch.ps1, after the session's process has exited.
"""

from __future__ import annotations

import argparse
import json
import ntpath
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
NOTEPAD = r"C:\Windows\System32\notepad.exe"


class CleanupWorld:
    """Reads, and closes only through the guard's cleanup rules."""

    def __init__(self, run_dir: Path, targets_file: Path):
        import ctypes
        from ctypes import wintypes

        self.c, self.wt = ctypes, wintypes
        self.run_dir, self.targets_file = Path(run_dir).resolve(), Path(targets_file)
        self.u = ctypes.WinDLL("user32")
        u, H, D, U = self.u, wintypes.HWND, wintypes.DWORD, wintypes.UINT
        u.GetAncestor.argtypes, u.GetAncestor.restype = [H, U], H
        u.GetWindow.argtypes, u.GetWindow.restype = [H, U], H
        u.IsWindow.argtypes, u.IsWindowVisible.argtypes, u.IsIconic.argtypes = [H], [H], [H]
        u.GetWindowThreadProcessId.argtypes = [H, ctypes.POINTER(D)]
        u.GetWindowThreadProcessId.restype = D
        u.GetClassNameW.argtypes = [H, wintypes.LPWSTR, ctypes.c_int]
        u.PostMessageW.argtypes, u.PostMessageW.restype = [H, U, wintypes.WPARAM, wintypes.LPARAM], wintypes.BOOL
        u.SendMessageW.argtypes, u.SendMessageW.restype = [H, U, wintypes.WPARAM, wintypes.LPARAM], wintypes.LPARAM
        u.FindWindowExW.argtypes, u.FindWindowExW.restype = [H, H, wintypes.LPCWSTR, wintypes.LPCWSTR], H

    def clock(self) -> float:
        return time.time()

    # ---- reading
    def window_exists(self, handle) -> bool:
        return bool(handle) and bool(self.u.IsWindow(int(handle)))

    def pid_of(self, handle) -> int:
        pid = self.wt.DWORD(0)
        self.u.GetWindowThreadProcessId(int(handle), self.c.byref(pid))
        return int(pid.value)

    def _class(self, handle) -> str:
        buf = self.c.create_unicode_buffer(64)
        self.u.GetClassNameW(int(handle), buf, 64)
        return buf.value

    def _state(self, handle) -> list:
        return [bool(self.u.IsWindowVisible(int(handle))), bool(self.u.IsIconic(int(handle)))]

    def chrome_still_ours(self, chrome: dict) -> tuple:
        from tests.integration import isolated_browser as iso
        from tests.integration import live_session_guard as guard

        return iso.still_ours(chrome.get("proof"), guard.window_identity(str(chrome["handle"])))

    def notepad_still_ours(self, note: dict) -> tuple:
        from app.bootstrap import procs

        pid, handle = int(note.get("pid") or 0), str(note.get("handle") or "")
        if not pid or not self.window_exists(handle) or self.pid_of(handle) != pid:
            return False, "window_not_of_the_process"
        if abs(float(procs.creation_time(pid) or 0) - float(note.get("started") or -1)) > 0.001:
            return False, "process_start_differs"
        if ntpath.normcase(procs.image_path(pid) or "") != ntpath.normcase(NOTEPAD):
            return False, "not_notepad"
        test_file = str(note.get("file") or "")
        if not test_file or ntpath.normcase(test_file) not in ntpath.normcase(procs.command_line(pid) or ""):
            return False, "not_the_test_file"
        if not ntpath.normcase(test_file).startswith(ntpath.normcase(str(self.run_dir)) + "\\"):
            return False, "test_file_outside_the_run"
        return True, "ours"

    def dialogs_of(self, chrome: dict) -> list:
        from app.desktop.drivers import windows_uia as wd

        # (after 16:45) every #32770 owned by the test window, whatever its process: whether it is
        # the test's own is decided by dialog_proven, never by the process here.
        out = []
        for w in wd.list_windows(max_windows=400):
            h = int(w["window_handle"])
            if self._class(h) != "#32770":
                continue
            owner = int(self.u.GetWindow(h, 4) or 0)                         # GW_OWNER
            if owner and int(self.u.GetAncestor(owner, 2) or 0) == int(chrome["handle"]):
                out.append(str(h))
        return out

    def find_pending_chrome(self, pending: dict) -> dict:
        """The Chrome a session started but did not live to prove (owned.json `chrome_pending`):
        exactly one main window whose process is a browser MAIN process of an approved Chrome
        install, started after the note, with the noted fresh profile on its command line -
        tests/integration/isolated_browser.classify says 'ours'. {handle, pid, proof} or {why}."""
        from app.browser import system_browser_discovery as disc
        from app.desktop.drivers import windows_uia as wd
        from tests.integration import isolated_browser as iso
        from tests.integration import live_session_guard as guard

        profile = str(pending.get("profile") or "")
        launched_at = float(pending.get("launched_after") or 0.0)
        if not profile or not launched_at or not ntpath.isabs(profile):
            return {"why": "launch_note_incomplete"}
        exes = {ntpath.normcase(x): x for x in iso.approved_executables()}
        mine = []
        for w in wd.list_windows(max_windows=400):
            if str(w.get("process_name") or "").lower() != "chrome.exe" or not disc.is_main_window(w):
                continue
            h = str(w["window_handle"])
            ident = guard.window_identity(h)
            exe = exes.get(ntpath.normcase(str(ident.get("image") or "")))
            if not exe:
                continue
            launched = {"pid": int(ident.get("pid") or 0), "started": float(ident.get("started") or 0.0)}
            if iso.classify(ident, launched=launched, profile=profile, exe=exe, launched_at=launched_at) == "ours":
                mine.append((h, ident, exe))
        if not mine:
            return {"why": "no_window"}
        if len(mine) > 1:
            return {"why": "more_than_one_window"}
        h, ident, exe = mine[0]
        return {"handle": h, "pid": int(ident["pid"]),
                "proof": iso.proof_of(h, ident, profile=profile, exe=exe, launched_at=launched_at)}

    def dialog_proven(self, dialog: str, chrome: dict) -> tuple:
        """The test Chrome's main process's dialog, or a proven child's (p0f_dialog_owner)."""
        from tests.integration import p0f_dialog_owner as owner

        ok, why, _proof = owner.verify(owner.read_facts(dialog, stop_at=int(chrome["pid"])), chrome)
        return ok, why

    def run_processes_left(self) -> list:
        """Chrome / Notepad processes whose command line names this run's folder (read only)."""
        from app.bootstrap import procs

        run = ntpath.normcase(str(self.run_dir))
        left = []
        for pid, (_parent, exe) in procs.snapshot().items():
            if str(exe).lower() in ("chrome.exe", "notepad.exe") and run in ntpath.normcase(procs.command_line(pid) or ""):
                left.append(int(pid))
        return left

    def owner_browser_windows(self, *, exclude: set) -> dict:
        from app.browser import system_browser_discovery as disc
        from app.desktop.drivers import windows_uia as wd
        from app.safety import browser_desktop_guard as bg
        from tests.integration import live_session_guard as guard

        out = {}
        for w in wd.list_windows(max_windows=400):
            pid = int(w.get("process_id") or 0)
            if str(w.get("process_name") or "").lower() in bg.BROWSER_EXES and pid not in exclude \
                    and disc.is_main_window(w):
                ident = guard.window_identity(str(w["window_handle"]))
                out[str(w["window_handle"])] = {"pid": pid, "started": float(ident.get("started") or 0.0),
                                                "state": self._state(w["window_handle"])}
        return out

    # ---- the only two things it may do, each checked again by the guard
    def set_targets(self, *, input_pids, close_handles) -> None:
        tmp = self.targets_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"input_pids": [int(p) for p in input_pids],
                                   "close_handles": [int(h) for h in close_handles if str(h).isdigit()]}),
                       encoding="utf-8")
        os.replace(tmp, self.targets_file)

    def post_close(self, handle) -> None:
        self.u.PostMessageW(int(handle), 0x0010, 0, 0)                  # WM_CLOSE, as its close button

    def drop_notepad_changes(self, note: dict) -> None:
        edit = int(self.u.FindWindowExW(int(note["handle"]), None, "Edit", None) or 0)
        if edit:
            self.u.SendMessageW(edit, 0x00B9, 0, 0)                     # EM_SETMODIFY(FALSE)


def guard_state(expected: str) -> dict:
    info = getattr(sys.modules.get("sitecustomize"), "P0F_GUARD", None) or {}
    return {"ok": bool(info) and info.get("mode") == expected, "mode": info.get("mode"),
            "run_started": info.get("run_started")}


def selfcheck() -> int:
    state = guard_state("dry")
    out = {"guard": state, "imports": {}}
    if not state["ok"]:
        print(json.dumps({**out, "ok": False, "why": "run this under the guard in dry mode"}, indent=1))
        return 2
    for name in ("tests.integration.p0f_live_cleanup", "tests.integration.isolated_browser",
                 "tests.integration.live_session_guard", "app.bootstrap.procs", "app.desktop.drivers.windows_uia",
                 "app.browser.system_browser_discovery", "app.safety.browser_desktop_guard"):
        __import__(name)
        out["imports"][name] = "imported, nothing called"
    out["ok"] = True
    print(json.dumps(out, indent=1))
    return 0


def run(run_dir: Path, test_exit) -> int:
    from tests.integration import p0f_live_cleanup as pc

    state = guard_state("cleanup")
    if not state["ok"] or not state.get("run_started"):
        print("refused: the outer guard is not in place in cleanup mode")
        return 2
    world = CleanupWorld(run_dir, Path(os.environ["XIAOYAN_P0F_TARGETS"]))
    record = pc.Cleanup(world, run_dir, test_exit=test_exit).run()
    print(json.dumps({"completed": record.get("completed"), "closed": record.get("closed"),
                      "manual_review": record.get("manual_review"),
                      "owner_windows": record.get("owner_windows")}, ensure_ascii=False), flush=True)
    return 0 if record.get("completed") else 4


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selfcheck")
    r = sub.add_parser("run")
    r.add_argument("--run-dir", required=True, type=Path)
    r.add_argument("--test-exit", default="")
    a = ap.parse_args()
    if a.cmd == "selfcheck":
        return selfcheck()
    code = int(a.test_exit) if str(a.test_exit).lstrip("-").isdigit() else None
    return run(a.run_dir.resolve(), code)


if __name__ == "__main__":
    raise SystemExit(main())
