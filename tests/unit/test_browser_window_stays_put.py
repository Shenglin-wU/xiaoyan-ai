"""With several Chrome windows open, 小言 keeps working in the one it started in.

Re-picking 「the first browser window」 before every action opened YouTube Studio in
one window and read 「人民幣轉台幣」 in another on the next step.

P0d (2026-12-01): 「the one it started in」 is the calling TASK's own window. One window kept
for the whole program handed a new task whatever the last one had left open (P0c K25); only
a job's own pinned window is still kept that way.
"""

from __future__ import annotations

from app.browser import runtime_router as rr
from app.browser import task_binding
from app.browser.window_identity import WindowIdentity


def _windows(*rows):
    return lambda max_windows=120: [dict(r) for r in rows]


BOTH = ({"window_handle": 111, "process_name": "chrome.exe", "title": "人民幣轉台幣 - Google Chrome"},
        {"window_handle": 222, "process_name": "chrome.exe", "title": "YouTube Studio - Google Chrome"})


def _bind(handle: str) -> None:
    task_binding.bind(task_binding.task_key(), WindowIdentity(handle, 7, 70, r"c:\x\chrome.exe"))


def test_the_window_a_task_works_in_is_kept_while_it_is_open(monkeypatch):
    from app.desktop.drivers import windows_uia as win

    monkeypatch.setattr(win, "list_windows", _windows(*BOTH))
    _bind("222")
    got = rr._window_we_work_in()
    assert got and got["window_handle"] == "222"


def test_the_program_wide_handle_hands_no_window_to_a_task(monkeypatch):
    """Stricter (P0d W1): what another task left 「in use」 is not this task's window."""
    from app.desktop.drivers import windows_uia as win

    monkeypatch.setitem(rr._NORMAL_HANDLE, "handle", "222")
    monkeypatch.setattr(win, "list_windows", _windows(*BOTH))
    assert rr._window_we_work_in() is None


def test_a_jobs_own_pinned_window_is_still_kept(monkeypatch):
    from app.desktop.drivers import windows_uia as win

    monkeypatch.setitem(rr._NORMAL_HANDLE, "handle", "222")
    monkeypatch.setitem(rr._NORMAL_HANDLE, "pinned", True)
    monkeypatch.setattr(win, "list_windows", _windows(*BOTH))
    got = rr._window_we_work_in()
    assert got and got["window_handle"] == "222"


def test_a_closed_or_foreign_window_is_picked_again(monkeypatch):
    from app.desktop.drivers import windows_uia as win

    _bind("222")
    monkeypatch.setattr(win, "list_windows", _windows(
        {"window_handle": 111, "process_name": "chrome.exe", "title": "x - Google Chrome"}))
    assert rr._window_we_work_in() is None          # closed
    monkeypatch.setattr(win, "list_windows", _windows(
        {"window_handle": 222, "process_name": "notepad.exe", "title": "記事本"}))
    assert rr._window_we_work_in() is None          # the handle now belongs to something else
    task_binding.unbind(task_binding.task_key())
    assert rr._window_we_work_in() is None          # nothing chosen yet
