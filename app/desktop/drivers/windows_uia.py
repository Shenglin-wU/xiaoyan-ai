"""Windows window / process driver via Win32 (ctypes).

Provides the read + window-control primitives the desktop service needs:
foreground window, visible window list, process name, focus, control-text
read (WM_GETTEXT) and write (WM_SETTEXT). All ctypes argtypes/restypes are set
explicitly so 64-bit handle/pointer values are never truncated.

Named windows_uia.py per the desktop runtime layout; true UI-Automation
element-tree enumeration is a future backend. These Win32 primitives are the
robust, integration-provable base layer.
"""

from __future__ import annotations

import sys
from typing import Callable, Optional

_AVAILABLE = sys.platform == "win32"


def available() -> bool:
    return _AVAILABLE


def _w():
    """Bind user32/kernel32 with explicit signatures. Raises on non-Windows."""
    import ctypes
    from ctypes import wintypes

    u = ctypes.windll.user32
    k = ctypes.windll.kernel32

    u.GetForegroundWindow.restype = wintypes.HWND
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.IsWindowVisible.restype = wintypes.BOOL
    u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    u.GetWindowTextLengthW.restype = ctypes.c_int
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowTextW.restype = ctypes.c_int
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetClassNameW.restype = ctypes.c_int
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowThreadProcessId.restype = wintypes.DWORD
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.GetWindowRect.restype = wintypes.BOOL
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.SetForegroundWindow.restype = wintypes.BOOL
    u.BringWindowToTop.argtypes = [wintypes.HWND]
    u.BringWindowToTop.restype = wintypes.BOOL
    u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    u.AttachThreadInput.restype = wintypes.BOOL
    u.GetCurrentThreadId = k.GetCurrentThreadId
    u.GetCurrentThreadId.restype = wintypes.DWORD
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.ShowWindow.restype = wintypes.BOOL
    u.IsIconic.argtypes = [wintypes.HWND]
    u.IsIconic.restype = wintypes.BOOL
    u.IsZoomed.argtypes = [wintypes.HWND]
    u.IsZoomed.restype = wintypes.BOOL
    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.SendMessageW.restype = wintypes.LPARAM
    u.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    u.FindWindowExW.restype = wintypes.HWND
    u.EnumWindows.restype = wintypes.BOOL
    u.EnumChildWindows.restype = wintypes.BOOL

    k.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    k.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    return ctypes, wintypes, u, k


SW_RESTORE = 9
SW_MAXIMIZE = 3
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WM_SETTEXT = 0x000C
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _window_text(u, ctypes, wintypes, hwnd) -> str:
    n = u.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class_name(u, ctypes, hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    u.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _process_of(u, k, ctypes, wintypes, hwnd) -> tuple[int, str]:
    pid, name, _full = _process_and_path(u, k, ctypes, wintypes, hwnd)
    return pid, name


def _process_and_path(u, k, ctypes, wintypes, hwnd) -> tuple[int, str, str]:
    pid = wintypes.DWORD(0)
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    name = ""
    full = ""
    h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if h:
        try:
            size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(1024)
            if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                full = buf.value
                name = full.rsplit("\\", 1)[-1]
        finally:
            k.CloseHandle(h)
    return pid.value, name, full


def _rect(u, ctypes, wintypes, hwnd) -> dict:
    r = wintypes.RECT()
    if u.GetWindowRect(hwnd, ctypes.byref(r)):
        return {"left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom,
                "width": r.right - r.left, "height": r.bottom - r.top}
    return {}


def window_info(hwnd) -> dict:
    ctypes, wintypes, u, k = _w()
    pid, pname, ppath = _process_and_path(u, k, ctypes, wintypes, hwnd)
    return {
        "title": _window_text(u, ctypes, wintypes, hwnd),
        "class_name": _class_name(u, ctypes, hwnd),
        "process_name": pname,
        "process_path": ppath,
        "process_id": pid,
        "window_handle": str(int(hwnd) if hwnd else 0),
        "bounds": _rect(u, ctypes, wintypes, hwnd),
    }


def window_owner(hwnd) -> tuple[bool, int]:
    """(readable, owner) - the window that OWNS this one (GW_OWNER), as the system says.

    (True, 0): it has no owner - or it is not a window at all, in which case window_info reads
    no process for it either and the browser guard already treats it as unknown.
    (False, 0): the system did not say (an error other than "no owner"): not knowing.
    A private user32 with exact signatures and its own last-error: a handle is pointer-sized,
    and GetWindow's NULL means both "no owner" and "failed" - only the error tells them apart.
    """
    import ctypes
    from ctypes import wintypes

    try:
        text = str(int(hwnd)) if str(hwnd).strip().lstrip("-").isdigit() else ""
        if not text or not int(text):
            return True, 0
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.IsWindow.argtypes, u.IsWindow.restype = [wintypes.HWND], wintypes.BOOL
        u.GetWindow.argtypes, u.GetWindow.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
        if not u.IsWindow(int(text)):
            return True, 0
        ctypes.set_last_error(0)
        owner = u.GetWindow(int(text), 4)                               # GW_OWNER
        if owner:
            return True, int(owner)
        err = ctypes.get_last_error()
        return (True, 0) if err == 0 else (False, 0)
    except Exception:  # noqa: BLE001 - not readable is not knowing, never "no owner"
        return False, 0


def exists(handle: str) -> bool:
    """Is this window still there (IsWindow)."""
    ctypes, wintypes, u, k = _w()
    hwnd = _hwnd_from_str(handle)
    return bool(hwnd) and bool(u.IsWindow(hwnd))


def get_foreground() -> Optional[dict]:
    ctypes, wintypes, u, k = _w()
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return None
    return window_info(hwnd)


def list_windows(max_windows: int = 60) -> list[dict]:
    ctypes, wintypes, u, k = _w()
    results: list[dict] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if len(results) >= max_windows:
            return False
        if not u.IsWindowVisible(hwnd):
            return True
        title = _window_text(u, ctypes, wintypes, hwnd)
        if not title:
            return True
        cls = _class_name(u, ctypes, hwnd)
        if cls in ("Progman", "WorkerW", "Shell_TrayWnd"):
            return True
        pid, pname, ppath = _process_and_path(u, k, ctypes, wintypes, hwnd)
        results.append({
            "title": title, "class_name": cls, "process_name": pname,
            "process_path": ppath, "process_id": pid, "window_handle": str(int(hwnd)),
            "bounds": _rect(u, ctypes, wintypes, hwnd),
        })
        return True

    u.EnumWindows(WNDENUMPROC(_cb), 0)
    return results


def _hwnd_from_str(handle: str):
    from ctypes import wintypes

    try:
        return wintypes.HWND(int(handle))
    except Exception:  # noqa: BLE001
        return None


def focus(handle: str) -> bool:
    """Bring a window to the foreground reliably.

    Windows blocks SetForegroundWindow from a process that doesn't own the
    current foreground window, so we temporarily attach our input thread to the
    target window's thread (the classic AttachThreadInput workaround), then
    confirm the foreground actually changed.
    """
    import time

    ctypes, wintypes, u, k = _w()
    hwnd = _hwnd_from_str(handle)
    if hwnd is None:
        return False
    from app.runtime import input_gate

    # Taking the front is an input to the owner's desktop: it passes the owner-input gate.
    input_gate.check("window_focus", str(handle))
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, SW_RESTORE)
    if input_gate.dispatch("window_focus", str(handle), lambda: u.SetForegroundWindow(hwnd)):
        return True
    input_gate.check("window_focus", str(handle))
    # Fallback: attach thread input to defeat the foreground lock.
    fg = u.GetForegroundWindow()
    fg_thread = u.GetWindowThreadProcessId(fg, None) if fg else 0
    tgt_thread = u.GetWindowThreadProcessId(hwnd, None)
    cur_thread = u.GetCurrentThreadId()
    attached_fg = u.AttachThreadInput(cur_thread, fg_thread, True) if fg_thread else False
    attached_tgt = u.AttachThreadInput(cur_thread, tgt_thread, True) if tgt_thread else False
    try:
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
    finally:
        if attached_fg:
            u.AttachThreadInput(cur_thread, fg_thread, False)
        if attached_tgt:
            u.AttachThreadInput(cur_thread, tgt_thread, False)
    # The switch lands a few tenths of a second later from a background process (小言's
    # server): checked after 0.05 s it read as failed while LINE came to the front 0.4 s
    # later, and the model was told focus_failed twice (live LINE test, 2026-11-09).
    for _ in range(15):
        time.sleep(0.04)
        if u.GetForegroundWindow() == hwnd:
            return True
    return False


def window_state(handle: str) -> dict:
    """Is the window maximized, and where is it - read only, the window is not touched."""
    ctypes, wintypes, u, _k = _w()
    hwnd = _hwnd_from_str(handle)
    if hwnd is None:
        return {"ok": False}
    return {"ok": True, "maximized": bool(u.IsZoomed(hwnd)), "minimized": bool(u.IsIconic(hwnd)),
            "bounds": _rect(u, ctypes, wintypes, hwnd)}


def desktop_presence(handle: str) -> dict:
    """Is this top-level window somewhere the owner can see it: {"exists", "visible",
    "minimized", "cloaked", "bounds"}. Each of the three states is True / False, or None
    when it could not be read - a caller that needs to know treats None as 「not known」.
    Cloaked is how the system hides a window that still counts as visible (another virtual
    desktop). Reading only: the window is not touched."""
    out: dict = {"exists": False, "visible": None, "minimized": None, "cloaked": None, "bounds": None}
    ctypes, wintypes, u, _k = _w()
    hwnd = _hwnd_from_str(handle)
    if hwnd is None or not hwnd.value or not u.IsWindow(hwnd):
        return out
    out["exists"] = True
    out["visible"] = bool(u.IsWindowVisible(hwnd))
    out["minimized"] = bool(u.IsIconic(hwnd))
    out["bounds"] = _rect(u, ctypes, wintypes, hwnd) or None
    try:
        dwm = ctypes.windll.dwmapi
        dwm.DwmGetWindowAttribute.restype = ctypes.c_long
        dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                              wintypes.DWORD]
        value = wintypes.DWORD(0)
        if dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(value), ctypes.sizeof(value)) == 0:   # DWMWA_CLOAKED
            out["cloaked"] = bool(value.value)
    except Exception:  # noqa: BLE001 - not readable stays None, never 「not cloaked」
        pass
    return out


def maximize(handle: str) -> dict:
    """Force a top-level window through restore -> maximize and verify the result.

    Re-applying maximize is intentional: Chrome can retain a stale WebContents size
    after display-scaling or monitor changes even while its outer frame looks
    maximized. The restore transition makes Windows send a real resize before the
    final maximize, so the page viewport reflows to the full client area.
    """
    import time

    ctypes, wintypes, u, _k = _w()
    hwnd = _hwnd_from_str(handle)
    if hwnd is None:
        return {"success": False, "maximized": False, "error": "invalid_window_handle"}
    from app.runtime import input_gate

    # Changing a window's size is window control: it passes the owner-input gate like every
    # other input (2026-11-29 audit: it was the one that did not).
    def resize():
        u.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.06)
        u.ShowWindow(hwnd, SW_MAXIMIZE)

    input_gate.dispatch("window_maximize", str(handle), resize)
    time.sleep(0.16)
    maximized = bool(u.IsZoomed(hwnd))
    return {
        "success": maximized,
        "maximized": maximized,
        "window_handle": str(int(hwnd.value or 0)),
        "bounds": _rect(u, ctypes, wintypes, hwnd),
        "verified": maximized,
    }


def find_window(title: Optional[str] = None, process_name: Optional[str] = None,
                handle: Optional[str] = None) -> Optional[dict]:
    if handle:
        ctypes, wintypes, u, k = _w()
        hwnd = _hwnd_from_str(handle)
        if hwnd and u.IsWindowVisible(hwnd):
            return window_info(hwnd)
    wins = list_windows(max_windows=200)
    if title:
        t = title.lower()
        for w in wins:
            if t in w["title"].lower():
                return w
    if process_name:
        pn = process_name.lower()
        for w in wins:
            if pn in (w["process_name"] or "").lower():
                return w
    return None


def _edit_child(u, hwnd):
    """Find a classic text-edit child control (Notepad/edit boxes)."""
    from ctypes import wintypes

    for cls in ("Edit", "RICHEDIT50W", "RichEdit20W"):
        child = u.FindWindowExW(hwnd, None, cls, None)
        if child:
            return child
    return None


def has_edit_child(handle: str) -> bool:
    """True if the window has a standard text-edit control we can write directly."""
    ctypes, wintypes, u, k = _w()
    hwnd = _hwnd_from_str(handle)
    if hwnd is None:
        return False
    return bool(_edit_child(u, hwnd))


def read_control_text(handle: str) -> Optional[str]:
    """Read text of the window's primary edit control (for verification).

    Returns the control text, or the window title text if no edit control.
    """
    ctypes, wintypes, u, k = _w()
    hwnd = _hwnd_from_str(handle)
    if hwnd is None:
        return None
    target = _edit_child(u, hwnd) or hwnd
    length = u.SendMessageW(target, WM_GETTEXTLENGTH, 0, 0)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(int(length) + 1)
    u.SendMessageW(target, WM_GETTEXT, int(length) + 1,
                   ctypes.cast(buf, ctypes.c_void_p).value)
    return buf.value


def child_controls(handle: str, max_controls: int = 80) -> list[dict]:
    """Enumerate the visible child controls of a top-level window (window-level
    snapshot). Each entry: class_name, text, enabled, visible, bounds. This is a
    Win32 control list, not a full UIA tree, but it is honest and useful."""
    ctypes, wintypes, u, k = _w()
    hwnd = _hwnd_from_str(handle)
    if hwnd is None:
        return []
    u.IsWindowEnabled.argtypes = [wintypes.HWND]
    u.IsWindowEnabled.restype = wintypes.BOOL
    out: list[dict] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(child, _lp):
        if len(out) >= max_controls:
            return False
        visible = bool(u.IsWindowVisible(child))
        cls = _class_name(u, ctypes, child)
        # control text: try WM_GETTEXT (works for buttons/edits/labels)
        length = u.SendMessageW(child, WM_GETTEXTLENGTH, 0, 0)
        text = ""
        if 0 < length < 4096:
            buf = ctypes.create_unicode_buffer(int(length) + 1)
            u.SendMessageW(child, WM_GETTEXT, int(length) + 1,
                           ctypes.cast(buf, ctypes.c_void_p).value)
            text = buf.value
        out.append({
            "class_name": cls, "text": text, "visible": visible,
            "enabled": bool(u.IsWindowEnabled(child)),
            "control_handle": str(int(child)),
            "bounds": _rect(u, ctypes, wintypes, child),
        })
        return True

    u.EnumChildWindows(hwnd, WNDENUMPROC(_cb), 0)
    return out


def set_control_text(handle: str, text: str) -> bool:
    """Set the window's primary edit control text directly (WM_SETTEXT)."""
    ctypes, wintypes, u, k = _w()
    hwnd = _hwnd_from_str(handle)
    if hwnd is None:
        return False
    # Only a real edit control. Without one, WM_SETTEXT on the window itself RENAMES it:
    # LINE's chat window 「測試聯絡人」 was retitled with the message, the title read back
    # equal, and 「已設定文字內容」 was reported while the box still held the old text
    # (live LINE test, 2026-11-09).
    target = _edit_child(u, hwnd) or (hwnd if _is_edit_class(u, hwnd) else None)
    if not target:
        return False
    buf = ctypes.create_unicode_buffer(text or "")
    from app.runtime import input_gate

    input_gate.dispatch("window_set_text", str(handle),
                        lambda: u.SendMessageW(target, WM_SETTEXT, 0, ctypes.cast(buf, ctypes.c_void_p).value))
    return True


def _is_edit_class(u, hwnd) -> bool:
    import ctypes as _c

    name = _c.create_unicode_buffer(64)
    u.GetClassNameW(hwnd, name, 64)
    return name.value.lower() in ("edit", "richedit20w", "richedit50w", "richedit")



# --- the Windows common file dialog ------------------------------------------------
# Control IDs Windows gives the Open dialog. Proven on this machine by opening a
# dialog, setting 1148's edit and clicking IDOK: the dialog closed and returned
# exactly that path.
_FILE_NAME_COMBO = 1148      # cmb13 -- the file-name box (ComboBoxEx32 > ComboBox > Edit)
_FILE_NAME_EDIT = 1152       # edt1  -- the same box on older dialogs
_IDOK = 1
_DIALOG_USER32 = None


def _dialog_user32():
    """A private user32 with the exact signatures below.

    Declaring argtypes on ctypes.windll.user32 changes those functions for the whole
    process, which is how one module's signature ends up breaking another's call.
    """
    global _DIALOG_USER32
    if _DIALOG_USER32 is None:
        import ctypes
        from ctypes import wintypes

        lib = ctypes.WinDLL("user32")
        lib.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                     wintypes.WPARAM, wintypes.LPARAM]
        lib.SendMessageW.restype = ctypes.c_ssize_t
        lib.GetDlgItem.argtypes = [wintypes.HWND, ctypes.c_int]
        lib.GetDlgItem.restype = wintypes.HWND
        lib.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND,
                                      wintypes.LPCWSTR, wintypes.LPCWSTR]
        lib.FindWindowExW.restype = wintypes.HWND
        lib.IsWindow.argtypes = [wintypes.HWND]
        lib.IsWindowVisible.argtypes = [wintypes.HWND]
        lib.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                     wintypes.WPARAM, wintypes.LPARAM]
        _DIALOG_USER32 = lib
    return _DIALOG_USER32


def _save_dialog_name_box(dialog: int):
    """The file-name box of a Windows 10 SAVE dialog.

    An Open dialog has it as a direct child (id 1148), which is all GetDlgItem can see.
    The Save dialog nests it three deep - FloatNotifySink > ComboBox > Edit, id 1001 -
    so saving through Notepad's own dialog found no box and saved nothing.
    """
    import ctypes
    from ctypes import wintypes

    u = ctypes.WinDLL("user32", use_last_error=True)   # private: shared argtypes stay untouched
    u.GetDlgCtrlID.argtypes = [wintypes.HWND]
    u.GetParent.argtypes = [wintypes.HWND]
    u.GetParent.restype = wintypes.HWND
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    found: list = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _):
        cls = ctypes.create_unicode_buffer(32)
        u.GetClassNameW(hwnd, cls, 32)
        if cls.value == "Edit" and u.GetDlgCtrlID(hwnd) == 1001 and u.IsWindowVisible(hwnd):
            parent = ctypes.create_unicode_buffer(32)
            u.GetClassNameW(u.GetParent(hwnd), parent, 32)
            if parent.value == "ComboBox":
                found.append(hwnd)
                return False
        return True

    u.EnumChildWindows(wintypes.HWND(int(dialog)), proc(visit), 0)
    return found[0] if found else None


def fill_file_dialog(handle: str, path: str, *, wait_s: float = 4.0) -> dict:
    """Put ``path`` in an open file dialog's file-name box and press its own OK.

    Replaces the previous route -- focus the dialog, desktop type_text, press Enter
    -- which failed on the real machine in two ways at once. type_text writes into
    the FIRST direct Edit child, and the file-name box is not a direct child: it is
    nested three deep, so the text went nowhere useful. And it APPENDS to what the
    box already holds, so what Enter submitted was not the path; Windows answered
    with a 「找不到檔案」 box, itself a dialog titled 開啟, stacked on the first.

    This addresses the box by its control ID, REPLACES its text, reads it back, and
    clicks the dialog's OK button directly -- no focus, no keystrokes. The dialog
    closing after that is the evidence the picker accepted the file.
    """
    import ctypes
    import time

    u = _dialog_user32()
    try:
        dialog = int(handle)
    except (TypeError, ValueError):
        return {"filled": False, "closed": False, "reason": "bad_dialog_handle"}
    if not u.IsWindow(dialog):
        return {"filled": False, "closed": False, "reason": "dialog_gone"}
    # A browser's dialog takes a file to a website: only the upload route, for this dialog,
    # this file and the window it checked the owner's agreement for (P0f F6).
    from app.safety import browser_desktop_guard

    refused = browser_desktop_guard.dialog_fill_refusal(str(dialog), str(path))
    if refused is not None:
        return refused

    edit = None
    combo = u.GetDlgItem(dialog, _FILE_NAME_COMBO)
    if combo:
        inner = u.FindWindowExW(combo, None, "ComboBox", None)
        edit = u.FindWindowExW(inner or combo, None, "Edit", None)
    if not edit:
        edit = u.GetDlgItem(dialog, _FILE_NAME_EDIT)
    if not edit:
        edit = _save_dialog_name_box(dialog)
    if not edit:
        return {"filled": False, "closed": False, "reason": "file_name_box_not_found"}

    # Checked again at the moment the path goes in - who owns the dialog and which process
    # shows it may have changed while the box was looked for - and the permit is spent here.
    refused = browser_desktop_guard.dialog_fill_refusal(str(dialog), str(path), consume=True)
    if refused is not None:
        return refused
    buf = ctypes.create_unicode_buffer(str(path))
    from app.runtime import input_gate

    input_gate.dispatch("dialog_set_text", "file name", lambda: u.SendMessageW(edit, WM_SETTEXT, 0, ctypes.addressof(buf)))
    length = u.SendMessageW(edit, WM_GETTEXTLENGTH, 0, 0)
    back = ctypes.create_unicode_buffer(max(1, length + 1))
    u.SendMessageW(edit, WM_GETTEXT, length + 1, ctypes.addressof(back))
    if back.value != str(path):
        return {"filled": False, "closed": False, "reason": "file_name_box_did_not_take_it",
                "box_reads": back.value}

    ok_button = u.GetDlgItem(dialog, _IDOK)
    if not ok_button:
        return {"filled": True, "closed": False, "reason": "ok_button_not_found"}
    # Pressing OK is what hands the file over: the dialog must still be the one the permit
    # was spent on, owned by the same window.
    refused = browser_desktop_guard.dialog_confirm_refusal(str(dialog), str(path))
    if refused is not None:
        return refused
    # POSTED, never sent. SendMessage is synchronous: when the name is refused, the
    # dialog shows its own error box from INSIDE our call, which Windows forbids for
    # an input-synchronous call (RPC_E_CANTCALLOUT_ININPUTSYNCCALL, 0x8001010D) --
    # measured here as a fatal exception in the dialog's thread. Against a browser's
    # dialog it would also have parked 小言's worker until a person dismissed the box.
    # Posting lets the dialog handle the click on its own time; the loop below waits.
    input_gate.dispatch("dialog_ok", "BM_CLICK", lambda: u.PostMessageW(ok_button, 0x00F5, 0, 0))

    deadline = time.time() + max(0.5, float(wait_s))
    while time.time() < deadline:
        if not u.IsWindow(dialog) or not u.IsWindowVisible(dialog):
            return {"filled": True, "closed": True, "reason": ""}
        time.sleep(0.1)
    # Still open: the dialog refused the name (typically it popped an error box).
    return {"filled": True, "closed": False, "reason": "dialog_did_not_accept_the_file"}
