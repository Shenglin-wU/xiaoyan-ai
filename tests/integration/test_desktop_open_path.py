"""desktop_open_path was stable, wired and refused to the model.

It is the ordinary 「open this file」 -- the thing a person does by double-clicking
-- and it passed every contract field except one: nothing had ever run it, so the
manifest carried no evidence for it and the exposure gate kept it hidden. A tool
that works and is never offered is the same as a tool that does not exist.

Opens a folder this test creates, in Explorer, and closes it again.
"""

from __future__ import annotations

import os
import time

import pytest

from app.agent import executor
from app.desktop import service
from app.tools import manifest

pytestmark = pytest.mark.skipif(not service.capability_ok(),
                                reason="desktop control available on Windows only")


def _run(name, args=None, *, confirmed=False):
    return executor.run_tool(name, args or {}, confirmed=confirmed)


def _close_explorer_showing(title_fragment: str) -> None:
    """Close the folder window this test opened, and leave nothing on the desktop.

    WM_CLOSE to the window, not taskkill: explorer.exe is the shell itself, and
    killing it takes the taskbar with it. The first version shelled out to
    Shell.Application and silently did nothing -- the window was still sitting there
    afterwards, in front, which is how a later check ended up reading an Explorer
    window instead of the browser it was looking for.
    """
    import ctypes

    # Wait for it before closing it. os.startfile returns immediately, so a close that
    # ran straight away found no window and left one on the user's desktop -- which is
    # exactly the debris a test is supposed to not leave.
    _run("desktop_wait_for", {"window_title": title_fragment, "timeout_seconds": 6})
    listed = _run("desktop_list_windows", {})
    for window in (listed.data or {}).get("windows") or []:
        title = str(window.get("title") or "").lower()
        process = str(window.get("process_name") or "").lower()
        if title_fragment.lower() not in title or "explorer" not in process:
            continue
        try:
            ctypes.windll.user32.PostMessageW(
                int(window["window_handle"]), 0x0010, 0, 0)   # WM_CLOSE
        except (KeyError, TypeError, ValueError):
            continue


def test_opening_a_folder_is_verified_by_the_window_that_appears(tmp_path):
    folder = tmp_path / "xiaoyan-open-path-test"
    folder.mkdir()
    (folder / "note.txt").write_text("屋況速記", encoding="utf-8")

    opened = _run("desktop_open_path", {"path": str(folder)})
    try:
        assert opened.success, opened.error_message
        # The window takes a moment; this is exactly what desktop_wait_for is for.
        appeared = _run("desktop_wait_for",
                        {"window_title": folder.name, "timeout_seconds": 10})
        assert appeared.success and appeared.verified, appeared.data
    finally:
        _close_explorer_showing(folder.name)
        time.sleep(0.3)


def test_a_path_that_is_not_there_is_refused_rather_than_reported_open():
    missing = _run("desktop_open_path",
                   {"path": r"C:\this-does-not-exist-xiaoyan\nowhere.txt"})
    assert not missing.success
    assert missing.error_type == "path_not_found"
    assert missing.executed is False


def test_an_empty_path_is_refused():
    empty = _run("desktop_open_path", {"path": "   "})
    assert not empty.success and empty.error_type == "missing_path"


def test_record_the_manifest(tmp_path):
    folder = tmp_path / "xiaoyan-open-path-manifest"
    folder.mkdir()
    opened = _run("desktop_open_path", {"path": str(folder)})
    try:
        assert opened.success
        manifest.record([{"tool_name": "desktop_open_path",
                          "test_name": "test_record_the_manifest",
                          "passed": True}])
    finally:
        _close_explorer_showing(folder.name)
