"""Real-machine integration (§15/§16): launch a real chrome.exe (isolated temp
profile, NO extension / CDP / Chrome-for-Testing), open a YouTube results page, and
prove candidate_extractor builds a REAL candidate_pool (count>0) from accessibility —
not a mock. Click+playback is exercised separately (it plays audio); this asserts the
perception layer that was the empty-pool root cause. Skips cleanly off-Windows / no
Chrome.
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


def _find_window(substr):
    out = []
    Proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        if not ctypes.windll.user32.IsWindowVisible(hwnd):
            return True
        n = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
        if not n:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, n + 1)
        cls = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetClassNameW(hwnd, cls, 256)
        if substr in buf.value and "Chrome_WidgetWin" in cls.value:
            out.append(hwnd)
        return True

    ctypes.windll.user32.EnumWindows(Proc(cb), 0)
    return out


@pytest.mark.skipif(sys.platform != "win32", reason="windows-only real browser test")
@pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_WEB") != "1",
                    reason="starts a real Chrome and picks its window by title alone (2026-11-30 audit): "
                           "only with an explicit XIAOYAN_LIVE_WEB=1")
def test_youtube_results_build_real_candidate_pool():
    import os
    if not os.path.exists(_CHROME):
        pytest.skip("Chrome not installed at the standard path")

    from app.browser import candidate_extractor

    tmp = tempfile.mkdtemp(prefix="xy_itl_")
    url = ("https://www.youtube.com/results?search_query="
           "%E7%86%B1%E8%A1%80%E9%9F%B3%E6%A8%82")  # 熱血音樂
    proc = subprocess.Popen([_CHROME, f"--user-data-dir={tmp}", "--no-first-run",
                             "--no-default-browser-check", "--new-window", url])
    try:
        hwnd = None
        for _ in range(40):
            time.sleep(0.7)
            w = _find_window("YouTube")
            if w:
                hwnd = w[0]
                break
        if not hwnd:
            pytest.skip("YouTube window did not appear (network/consent)")
        time.sleep(4.0)  # let renderer accessibility populate
        pool = candidate_extractor.extract(str(hwnd), query="熱血音樂")
        # REAL candidate_pool from the live page — the empty-pool bug is fixed.
        assert pool["available"] is True, pool.get("reason")
        assert pool["count"] > 0
        assert pool["source"] in ("uia", "uia_document", "msaa", "ia2", "focus", "visual")
        assert any(c.get("clickable_point") for c in pool["ranked"])
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)
