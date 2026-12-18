"""On the user's normal browser, uploading means filling Windows' own file dialog.

It did not work on the real machine. The old route focused the dialog, called the
desktop type_text, and pressed Enter -- and failed twice over. type_text writes into
the FIRST direct Edit child of the foreground window, and the dialog's file-name box
is nested three deep (ComboBoxEx32 > ComboBox > Edit), so the text did not land in
it. And type_text APPENDS, so Enter submitted a name that was not the path; Windows
answered with a 「找不到檔案」 box -- itself a dialog titled 開啟 -- stacked on top.
The page never received the file.

Separately, the dialog was found by title words alone (開啟 / Open / 上傳), and a
browser window is titled by its page: 「上傳影片 - YouTube Studio」 matched, on
exactly the page where a video gets uploaded.

This test opens a file dialog of ITS OWN -- no browser, nothing of the user's --
and drives it with the app's fill_file_dialog. Passing means Windows itself returned
the path we put in, which is the only thing that counts as the picker taking a file.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows file dialog")

TITLE = "小言檔案視窗測試"


class _OPENFILENAMEW(ctypes.Structure):
    _fields_ = [("lStructSize", wintypes.DWORD), ("hwndOwner", wintypes.HWND),
                ("hInstance", wintypes.HINSTANCE), ("lpstrFilter", wintypes.LPCWSTR),
                ("lpstrCustomFilter", wintypes.LPWSTR), ("nMaxCustFilter", wintypes.DWORD),
                ("nFilterIndex", wintypes.DWORD), ("lpstrFile", wintypes.LPWSTR),
                ("nMaxFile", wintypes.DWORD), ("lpstrFileTitle", wintypes.LPWSTR),
                ("nMaxFileTitle", wintypes.DWORD), ("lpstrInitialDir", wintypes.LPCWSTR),
                ("lpstrTitle", wintypes.LPCWSTR), ("Flags", wintypes.DWORD),
                ("nFileOffset", wintypes.WORD), ("nFileExtension", wintypes.WORD),
                ("lpstrDefExt", wintypes.LPCWSTR), ("lCustData", wintypes.LPARAM),
                ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", wintypes.LPCWSTR),
                ("pvReserved", ctypes.c_void_p), ("dwReserved", wintypes.DWORD),
                ("FlagsEx", wintypes.DWORD)]


def _open_own_dialog(result: dict, title: str) -> None:
    # The Explorer-style dialog is COM inside: on a thread that never called
    # CoInitializeEx it threw RPC_E_DISCONNECTED (0x80010108) and once took the whole
    # test run down with an access violation. A browser's dialog lives in the
    # browser's own process; only this test-owned one needs it.
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx(None, 0x2)          # COINIT_APARTMENTTHREADED
    try:
        _run_dialog(result, title)
    finally:
        ole32.CoUninitialize()


def _run_dialog(result: dict, title: str) -> None:
    comdlg32 = ctypes.WinDLL("comdlg32")
    buf = ctypes.create_unicode_buffer(1024)
    ofn = _OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(_OPENFILENAMEW)
    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
    ofn.nMaxFile = 1024
    ofn.lpstrTitle = title
    ofn.lpstrFilter = "All\0*.*\0\0"
    # EXPLORER | FILEMUSTEXIST | PATHMUSTEXIST: the modern dialog family browsers show.
    ofn.Flags = 0x00080000 | 0x00001000 | 0x00000800
    result["returned"] = bool(comdlg32.GetOpenFileNameW(ctypes.byref(ofn)))
    result["path"] = buf.value


def _find_dialog(title: str, timeout: float = 5.0):
    from app.desktop.drivers import windows_uia

    deadline = time.time() + timeout
    while time.time() < deadline:
        for window in windows_uia.list_windows(max_windows=80):
            if window.get("title") == title and window.get("class_name") == "#32770":
                return window
        time.sleep(0.1)
    return None


@pytest.fixture()
def own_dialog(tmp_path):
    """A file dialog this test owns, closed again whatever happens."""
    title = f"{TITLE} {time.time_ns()}"
    result: dict = {}
    worker = threading.Thread(target=_open_own_dialog, args=(result, title), daemon=True)
    worker.start()
    window = _find_dialog(title)
    try:
        yield window, result, worker
    finally:
        if window:
            ctypes.WinDLL("user32").PostMessageW(int(window["window_handle"]), 0x0010, 0, 0)
        worker.join(timeout=5)


def test_the_picker_returns_exactly_the_file_it_was_given(own_dialog, tmp_path):
    from app.desktop.drivers import windows_uia

    window, result, worker = own_dialog
    assert window, "the test's own file dialog never appeared"
    target = tmp_path / "xiaoyan-clip.mp4"
    target.write_bytes(b"\x00" * 128)

    filled = windows_uia.fill_file_dialog(window["window_handle"], str(target))
    worker.join(timeout=5)
    assert filled == {"filled": True, "closed": True, "reason": ""}, filled
    assert result.get("returned") is True, "Windows did not accept the file"
    assert result.get("path") == str(target), "Windows returned a different path"


def test_existing_text_in_the_box_is_replaced_not_appended_to(own_dialog, tmp_path):
    """The old route appended, and Enter then submitted garbage."""
    from app.desktop.drivers import windows_uia

    window, result, worker = own_dialog
    assert window
    u = windows_uia._dialog_user32()
    combo = u.GetDlgItem(int(window["window_handle"]), windows_uia._FILE_NAME_COMBO)
    inner = u.FindWindowExW(combo, None, "ComboBox", None)
    edit = u.FindWindowExW(inner or combo, None, "Edit", None)
    junk = ctypes.create_unicode_buffer("*.mp4 舊的文字")
    u.SendMessageW(edit, windows_uia.WM_SETTEXT, 0, ctypes.addressof(junk))

    target = tmp_path / "xiaoyan-replace.mp4"
    target.write_bytes(b"\x00" * 64)
    filled = windows_uia.fill_file_dialog(window["window_handle"], str(target))
    worker.join(timeout=5)
    assert filled["closed"], filled
    assert result.get("path") == str(target)


def test_a_file_that_does_not_exist_is_refused_by_the_dialog_and_said_so(own_dialog, tmp_path):
    """FILEMUSTEXIST: the dialog stays open and pops its own error. That is a refusal,
    and it must come back as one -- not as an upload."""
    from app.desktop.drivers import windows_uia

    window, result, worker = own_dialog
    assert window
    missing = tmp_path / "not-here.mp4"
    filled = windows_uia.fill_file_dialog(window["window_handle"], str(missing), wait_s=1.5)
    assert filled["filled"] is True
    assert filled["closed"] is False
    assert filled["reason"] == "dialog_did_not_accept_the_file"
    # Dismiss the error box Windows raised, so the fixture can close its dialog.
    for w in windows_uia.list_windows(max_windows=80):
        if w.get("class_name") == "#32770" and w.get("title") == window.get("title") \
                and w.get("window_handle") != window.get("window_handle"):
            ctypes.WinDLL("user32").PostMessageW(int(w["window_handle"]), 0x0010, 0, 0)


def test_a_handle_that_is_not_a_window_is_refused():
    from app.desktop.drivers import windows_uia

    assert windows_uia.fill_file_dialog("0", "C:/x.mp4")["reason"] == "dialog_gone"
    assert windows_uia.fill_file_dialog("not-a-handle", "C:/x.mp4")["reason"] == \
        "bad_dialog_handle"
