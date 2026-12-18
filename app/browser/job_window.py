"""A browser window of the job's own (M9 first milestone, 2026-11-16).

A scheduled job that operates a website opens a NEW window of the owner's installed
browser, works only in it, and closes only the tabs it opened. The owner's own windows
and tabs are never read from, typed into or closed - they may hold unsaved work.

It is the same normal, signed-in browser (no test browser, no special profile): what a
person would see is what 小言 sees and does.
"""

from __future__ import annotations

import contextlib
import logging
import subprocess
import time
from pathlib import Path
from typing import Iterator, Optional

logger = logging.getLogger("xiaoyan.job_window")

# Every browser process this module started: {pid, at, profile_dir}. A live session reads it to
# know which processes are its own - including one launched by a step it gave up on, whose
# window appears after the session's first look for it (2026-11-29 audit).
LAUNCHES: list[dict] = []


def launches_since(t: float) -> list[dict]:
    return [dict(x) for x in LAUNCHES if float(x.get("at") or 0) >= float(t)]


def _browser_windows(process: str) -> set[str]:
    """The program's MAIN windows only (title ends with the browser's name). A browser
    makes short-lived helper windows while it opens one; the first live run took such a
    helper for the new window and the page never opened (2026-11-16)."""
    from app.browser import system_browser_discovery as disc
    from app.desktop.drivers import windows_uia as wd

    return {str(w["window_handle"]) for w in wd.list_windows(max_windows=400)
            if str(w.get("process_name") or "").lower() == process.lower() and disc.is_main_window(w)}


def _installed_browser() -> Optional[dict]:
    from app.browser import system_browser_discovery as disc

    d = disc.discover_all()
    installed = d.get("installed") or []
    return next((b for b in installed if b.get("browser") == d.get("default_browser")), None) \
        or (installed[0] if installed else None)


def open_window(timeout_s: float = 10.0, *, profile_dir: str = "", url: str = "about:blank",
                pin: bool = True, settle_s: float = 0.0) -> dict:
    """Open a new window of the owner's browser. {ok, handle, process} or {ok: False, reason}.

    `profile_dir`: a browser profile of its own (M9-C observation): the same installed
    browser, but none of the owner's saved sign-ins, cookies or sessions - whoever signs
    in there does it by hand. Without it the window shares the owner's own profile.

    `pin`: the window becomes the program's pinned job window (M9 jobs). A task's own work
    window (browser.work_window) is NOT pinned: it is bound to that task only. `settle_s`:
    wait that long after the first new window appears and count again (`new_count`), so a
    browser that restored windows of its own is seen."""
    from app.browser import system_browser_discovery as disc
    from app.runtime import input_gate

    # Starting a browser is an action: never by a session worker after its session ended, and
    # never once the gate was stopped (input_gate.check_read).
    input_gate.check_read("launch_window")

    inst = _installed_browser()
    if not inst or not inst.get("executable_path"):
        return {"ok": False, "reason": "no_installed_browser"}
    process = str((disc._BROWSERS.get(inst["browser"]) or {}).get("process") or "chrome.exe")
    before = _browser_windows(process)
    args = [inst["executable_path"]]
    if profile_dir:
        Path(profile_dir).mkdir(parents=True, exist_ok=True)
        # Ordinary switches of the installed browser: a separate profile, and no first-run
        # questions in it. Nothing here hides that the browser is being operated.
        args += [f"--user-data-dir={profile_dir}", "--no-first-run", "--no-default-browser-check"]
    input_gate.check_read("launch_window")          # again: the lookups above took time
    proc = subprocess.Popen(args + ["--new-window", url or "about:blank"], close_fds=True)
    LAUNCHES.append({"pid": int(proc.pid), "at": time.time(), "profile_dir": str(profile_dir or ""),
                     "exe": str(inst["executable_path"])})
    del LAUNCHES[:-200]
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        time.sleep(0.4)
        new = _browser_windows(process) - before
        if new:
            if settle_s:
                time.sleep(settle_s)
                new = (_browser_windows(process) - before) or new
            handle = sorted(new)[0]
            if pin:
                from app.browser import runtime_router

                runtime_router.work_in_window(handle, pinned=True)
            return {"ok": True, "handle": handle, "process": process, "browser": inst["browser"],
                    "profile_dir": profile_dir, "url": url or "about:blank", "new_count": len(new),
                    "exe": str(inst["executable_path"])}
    return {"ok": False, "reason": "window_did_not_open"}


def close_window(handle: str, timeout_s: float = 5.0, *, leave_unsaved: bool = False,
                 report: dict | None = None) -> bool:
    """Close THIS window as its own ✕ would (WM_CLOSE to the window the job opened).
    Closing tabs by title is not used: a title can match a tab in the owner's windows.
    `report` (optional) is filled with why a window stayed open (close_window_reporting)."""
    out = close_window_reporting(handle, timeout_s, leave_unsaved=leave_unsaved)
    if report is not None:
        report.update(out)
    return bool(out.get("closed"))


def _gone(handle: str, timeout_s: float) -> bool:
    from app.desktop.drivers import windows_uia as wd

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if not any(str(w.get("window_handle")) == str(handle) for w in wd.list_windows(max_windows=400)):
            return True
        time.sleep(0.25)
    return False


def close_window_reporting(handle: str, timeout_s: float = 5.0, *, leave_unsaved: bool = False) -> dict:
    """close_window, saying why a window stayed open. A page holding unsaved input makes the
    browser ask 「要離開網站嗎？」 before the window closes (2026-12-07: a work window was left
    open behind that prompt). The prompt is answered 「離開」 only when the CALLER says the
    unsaved input may go (`leave_unsaved`: the window is the job's own and the job is over,
    cancelled or authorized - decided by the caller); otherwise the window stays, said."""
    import ctypes

    from app.runtime import input_gate

    try:
        # Closing the job's own window is cleanup, not input: it works after a stop and is
        # refused to a live session's worker thread (input_gate.cleanup).
        input_gate.cleanup("window_close", str(handle),
                           lambda: ctypes.WinDLL("user32").PostMessageW(int(handle), 0x0010, 0, 0))
    except input_gate.OwnerInterrupt:
        raise
    except Exception as exc:  # noqa: BLE001 - a window left open is said, never a crash
        logger.warning("job window %s not closed: %s", handle, exc)
        return {"closed": False, "reason": "close_refused"}
    if _gone(handle, timeout_s):
        return {"closed": True, "reason": ""}
    from app.browser import windows_uia_bridge as bridge

    prompt = bridge.leave_site_prompt(str(handle), press=False)
    if not prompt.get("found"):
        logger.warning("job window %s still open after closing", handle)
        return {"closed": False, "reason": "still_open"}
    if not leave_unsaved:
        logger.warning("job window %s still open: the page asks whether to leave unsaved input", handle)
        return {"closed": False, "reason": "leave_site_prompt", "unsaved_input": True}
    pressed = bridge.leave_site_prompt(str(handle), press=True)
    if not pressed.get("pressed"):
        logger.warning("job window %s: the leave-site prompt was not answered (%s)", handle, pressed.get("reason"))
        return {"closed": False, "reason": "leave_site_prompt_not_answered:" + str(pressed.get("reason") or "")}
    if _gone(handle, timeout_s):
        logger.info("job window %s closed; its unsaved page input was left", handle)
        return {"closed": True, "reason": "", "left_unsaved_input": True}
    return {"closed": False, "reason": "still_open_after_leave", "left_unsaved_input": True}


@contextlib.contextmanager
def window(*, profile_dir: str = "") -> Iterator[dict]:
    opened = open_window(profile_dir=profile_dir)
    try:
        yield opened
    finally:
        if opened.get("ok"):
            close_window(opened["handle"])
            from app.browser import runtime_router

            runtime_router.unpin_window(opened["handle"])
