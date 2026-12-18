"""desktop_close_window on the real desktop: the test opens its OWN Notepad, closes it through
the one execution path, and checks the window is gone. Nothing of the owner's is touched."""
from __future__ import annotations

import subprocess
import time

from app.agent import executor
from app.desktop.drivers import windows_uia as wd
from app.tools import manifest


def _notepads() -> set[str]:
    return {str(w["window_handle"]) for w in wd.list_windows(max_windows=400)
            if "notepad" in str(w.get("process_name") or "").lower()}


def test_the_tests_own_notepad_is_closed_and_checked_gone():
    before = _notepads()
    proc = subprocess.Popen(["notepad.exe"])
    mine: set[str] = set()
    for _ in range(30):
        time.sleep(0.3)
        mine = _notepads() - before
        if mine:
            break
    assert mine, "no Notepad window appeared"
    handle = next(iter(mine))
    try:
        res = executor.run_tool("desktop_close_window", {"window_handle": handle})
        assert res.success and res.verified, res.error_message or res.summary
        assert handle not in _notepads()
        manifest.record([{"tool_name": "desktop_close_window",
                          "test_name": "test_the_tests_own_notepad_is_closed_and_checked_gone", "passed": True}])
    finally:
        if proc.poll() is None:
            proc.kill()
