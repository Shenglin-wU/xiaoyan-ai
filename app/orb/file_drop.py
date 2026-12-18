"""Files dragged from Explorer onto the chat panel are handed to 小言.

Owner, 2026-11-09: 「我希望使用者把檔案拉到對話框就可以上傳，這樣比較簡單」. Tk has no
drag-and-drop of its own (tkdnd is not shipped), so the panel's top-level window is
marked to accept dropped files (DragAcceptFiles) and its window procedure is wrapped to
read WM_DROPFILES: a drop on any part of the panel - the messages, the input box - is
routed by Windows to the nearest window that accepts files, which is this one.

Nothing here touches the files: their paths go to `on_files` on Tk's own thread, and the
panel uploads them the way the ＋ button does.
"""

from __future__ import annotations

import logging
import sys
from typing import Callable

logger = logging.getLogger(__name__)

WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4
GA_ROOT = 2

_KEEP: list = []          # the wrapped procedures must outlive the call that made them


def paths_of(hdrop, shell32=None) -> list[str]:
    """The file paths a WM_DROPFILES handle carries (and the handle is released)."""
    import ctypes

    shell32 = shell32 or ctypes.windll.shell32
    out: list[str] = []
    try:
        count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
        for i in range(int(count)):
            size = shell32.DragQueryFileW(hdrop, i, None, 0) + 1
            buf = ctypes.create_unicode_buffer(size)
            shell32.DragQueryFileW(hdrop, i, buf, size)
            if buf.value:
                out.append(buf.value)
    finally:
        shell32.DragFinish(hdrop)
    return out


def enable(widget, on_files: Callable[[list[str]], None]) -> bool:
    """Accept files dropped on `widget`'s top-level window. False where it cannot be done
    (not Windows, no window yet); the ＋ button still works there."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32, shell32 = ctypes.windll.user32, ctypes.windll.shell32
        widget.update_idletasks()
        hwnd = user32.GetAncestor(wintypes.HWND(int(widget.winfo_id())), GA_ROOT)
        if not hwnd:
            return False
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        user32.GetWindowLongPtrW.restype = ctypes.c_void_p
        user32.GetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int)
        user32.SetWindowLongPtrW.restype = ctypes.c_void_p
        user32.SetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_void_p)
        user32.CallWindowProcW.restype = LRESULT
        user32.CallWindowProcW.argtypes = (ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                           wintypes.WPARAM, wintypes.LPARAM)
        shell32.DragQueryFileW.argtypes = (wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT)
        shell32.DragQueryFileW.restype = wintypes.UINT
        shell32.DragFinish.argtypes = (wintypes.HANDLE,)
        old = user32.GetWindowLongPtrW(hwnd, GWLP_WNDPROC)

        # The window procedure runs while Tk is dispatching the message: calling back into
        # Tk from there (even widget.after) breaks the interpreter's thread state - measured,
        # a fatal 「PyEval_RestoreThread … GIL is released」. The paths wait in a queue and
        # Tk's own timer hands them over.
        import queue

        dropped_q: "queue.Queue[list[str]]" = queue.Queue()

        def proc(h, msg, wparam, lparam):
            if msg == WM_DROPFILES:
                try:
                    dropped = paths_of(wintypes.HANDLE(wparam), shell32)
                    if dropped:
                        dropped_q.put(dropped)
                except Exception:  # noqa: BLE001 - a bad drop must not break the window
                    pass
                return 0
            return user32.CallWindowProcW(old, h, msg, wparam, lparam)

        def poll():
            try:
                while True:
                    on_files(dropped_q.get_nowait())
            except queue.Empty:
                pass
            except Exception:  # noqa: BLE001 - a failed hand-over must not stop the polling
                logger.warning("dropped files not handed over", exc_info=True)
            try:
                widget.after(250, poll)
            except Exception:  # noqa: BLE001 - the window is gone
                pass

        wrapped = WNDPROC(proc)
        _KEEP.append((wrapped, old))
        user32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, ctypes.cast(wrapped, ctypes.c_void_p))
        shell32.DragAcceptFiles(hwnd, True)
        widget.after(250, poll)
        return True
    except Exception:  # noqa: BLE001 - no drop then; the ＋ button still works
        logger.warning("file drop not available", exc_info=True)
        return False
