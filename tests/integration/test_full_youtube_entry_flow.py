"""Real-machine FULL user-entry YouTube flow (賈維斯化 §四): open the site + SEARCH
ONCE + Local Controller, on a live isolated real chrome.exe (no extension/CDP/
Chrome-for-Testing). Asserts search_count == 1 and a real candidate_pool — i.e. a
complete entry, NOT a pre-staged results page. Skips off-Windows / no Chrome.
"""

from __future__ import annotations

import ctypes
import shutil
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes

import os

import pytest

_CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def _find(substr):
    out = []
    P = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _):
        if not ctypes.windll.user32.IsWindowVisible(h):
            return True
        n = ctypes.windll.user32.GetWindowTextLengthW(h)
        if not n:
            return True
        b = ctypes.create_unicode_buffer(n + 1); ctypes.windll.user32.GetWindowTextW(h, b, n + 1)
        c = ctypes.create_unicode_buffer(256); ctypes.windll.user32.GetClassNameW(h, c, 256)
        if substr in b.value and "Chrome_WidgetWin" in c.value:
            out.append(h)
        return True
    ctypes.windll.user32.EnumWindows(P(cb), 0)
    return out


@pytest.mark.skipif(sys.platform != "win32", reason="windows-only real browser test")
@pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_WEB") != "1",
                    reason="starts a real Chrome and picks its window by title alone (2026-11-30 audit): "
                           "only with an explicit XIAOYAN_LIVE_WEB=1")
def test_full_youtube_entry_search_count_one():
    import os
    if not os.path.exists(_CHROME):
        pytest.skip("Chrome not installed at the standard path")
    from app.browser import media_entry

    tmp = tempfile.mkdtemp(prefix="xy_fe_")
    proc = subprocess.Popen([_CHROME, f"--user-data-dir={tmp}", "--no-first-run",
                             "--no-default-browser-check", "--new-window", "about:blank"])
    try:
        hwnd = None
        for _ in range(30):
            time.sleep(0.6)
            w = _find("about:blank") or _find("New Tab") or _find("新分頁")
            if w:
                hwnd = w[0]
                break
        if not hwnd:
            pytest.skip("isolated Chrome window did not appear")
        time.sleep(1.5)
        tc = media_entry.play("搖滾樂", handle=str(hwnd), results_wait_s=4.0)
        # FULL entry: exactly one search, real candidate_pool — not a pre-staged page.
        assert tc["search_count"] == 1
        assert tc["tabs_created"] in (0, 1)
        assert tc["candidate_count"] > 0, tc.get("why_stopped")
        assert tc["active_backend"] in ("existing_uia", "uia", "msaa", "ia2", "focus", "visual")
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)
