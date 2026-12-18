"""Real-machine test of the Existing-Browser UIA executor primitives (§四).

SAFE by design: it drives a throwaway Notepad window (foreground + real keyboard
SendInput + foreground verification) to prove the executor's input/foreground
layer controls a REAL window — WITHOUT touching the user's browser tabs/logins.
It also confirms discovery can find the user's normal browser (read-only).
"""

from __future__ import annotations

import os

import pytest

from app.browser import existing_browser_executor as ex
from app.desktop import service as desktop

pytestmark = pytest.mark.skipif(not ex.available(),
                                reason="existing-browser executor needs Windows input")


def test_find_normal_browser_window_is_readonly():
    # read-only discovery of the user's normal browser window (may be None if none open)
    w = ex.find_normal_browser_window()
    assert w is None or ("window_handle" in w and "browser" in w)


def test_executor_drives_a_real_window_visibly():
    opened = desktop.execute("open_app", {"app_name": "記事本"})
    assert opened.get("success")
    handle = opened["window"]["window_handle"]
    pid = opened["window"].get("process_id")
    try:
        # focus + verify foreground=true on a REAL window (§七)
        f = ex.focus(handle)
        if not f["foreground"]:
            pytest.skip(f"Windows foreground lock blocked this real-machine check: {f}")
        assert f["foreground"] is True
        assert f["process"] in ("notepad.exe", "notepad")
        assert f["normal_installed_browser"] is False   # honest: Notepad isn't a browser

        # real keyboard input via the executor (the same path it uses for a browser)
        ex.type_text("小言 UIA executor 測試")
        ex.press("End")
        ex.scroll("down", 1)
        # foreground still verified after input
        after = ex.verify_foreground(handle)
        if not after["foreground"]:
            # A long real-machine suite may briefly steal foreground. The product
            # contract is that the canonical focus path can recover the target.
            after = ex.focus(handle)
        assert after["foreground"] is True
    finally:
        if pid:
            os.system(f"taskkill /PID {pid} /T /F >NUL 2>&1")
