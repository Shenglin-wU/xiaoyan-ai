"""System-tray icon for the orb (pure ctypes Shell_NotifyIcon, no deps).

Runs its own hidden message-only window + message loop in a background thread.
This is the robust control surface that works in ANY orb mode — including true
click-through, where the orb itself can't be clicked. Menu callbacks are plain
callables supplied by the app (which marshal them onto the Tk thread).
"""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

# Windows-only (Shell_NotifyIcon + a message loop). Imports cleanly on macOS/Linux but the
# Tray becomes a no-op there; the macOS menu-bar item is a separate backend.
_AVAILABLE = sys.platform == "win32"
_u = ctypes.windll.user32 if _AVAILABLE else None
_k = ctypes.windll.kernel32 if _AVAILABLE else None
_s = ctypes.windll.shell32 if _AVAILABLE else None

WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_LBUTTONDBLCLK = 0x0203
NIM_ADD = 0
NIM_DELETE = 2
NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
LR_DEFAULTSIZE = 0x0040
MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
TPM_RIGHTBUTTON = 0x0002

LRESULT = ctypes.c_ssize_t
if _AVAILABLE:
    WNDPROCTYPE = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                                     ctypes.c_size_t, ctypes.c_ssize_t)
    _u.DefWindowProcW.restype = LRESULT
    _u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
else:
    WNDPROCTYPE = ctypes.c_void_p   # placeholder so _WNDCLASS still defines; run() no-ops on Mac


class _WNDCLASS(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROCTYPE),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


class _NID(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT),
                ("hIcon", wintypes.HICON), ("szTip", wintypes.WCHAR * 128)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


# menu ids
_ID_OPEN = 1
_ID_NORMAL = 2
_ID_AMBIENT = 3
_ID_THROUGH = 4
_ID_SETTINGS = 5
_ID_SHOW = 6
_ID_LARGE = 7
_ID_SMALL = 8
_ID_QUIT = 9


class Tray:
    def __init__(self, tooltip, icon_path, on_open, on_set_mode, on_settings, on_quit, get_mode,
                 on_show=None, on_resize=None):
        self.tooltip = tooltip
        self.icon_path = icon_path
        self.on_open = on_open
        self.on_set_mode = on_set_mode
        self.on_settings = on_settings
        self.on_quit = on_quit
        self.get_mode = get_mode
        self.on_show = on_show
        self.on_resize = on_resize
        self._hwnd = None
        self._nid = None
        self._proc_ref = None       # keep WNDPROC alive

    def run(self):
        """Blocking — call in a daemon thread. No-op on non-Windows (no Shell_NotifyIcon)."""
        if not _AVAILABLE:
            return
        hinst = _k.GetModuleHandleW(None)
        cls_name = "XiaoyanOrbTray"

        def wndproc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAY:
                if lparam == WM_LBUTTONUP or lparam == WM_LBUTTONDBLCLK:
                    self._safe(self.on_open)
                elif lparam == WM_RBUTTONUP:
                    self._popup(hwnd)
                return 0
            if msg == WM_COMMAND:
                self._on_cmd(wparam & 0xFFFF)
                return 0
            if msg == WM_DESTROY:
                _u.PostQuitMessage(0)
                return 0
            return _u.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._proc_ref = WNDPROCTYPE(wndproc)
        wc = _WNDCLASS()
        wc.lpfnWndProc = self._proc_ref
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        _u.RegisterClassW(ctypes.byref(wc))
        self._hwnd = _u.CreateWindowExW(0, cls_name, "小言對話球", 0, 0, 0, 0, 0,
                                        None, None, hinst, None)

        hicon = None
        if self.icon_path and os.path.exists(self.icon_path):
            hicon = _u.LoadImageW(None, self.icon_path, IMAGE_ICON, 0, 0,
                                  LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if not hicon:
            hicon = _u.LoadIconW(None, ctypes.c_wchar_p(32512))  # IDI_APPLICATION

        nid = _NID()
        nid.cbSize = ctypes.sizeof(_NID)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = hicon
        nid.szTip = self.tooltip[:127]
        _s.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
        self._nid = nid

        msg = wintypes.MSG()
        while _u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _u.TranslateMessage(ctypes.byref(msg))
            _u.DispatchMessageW(ctypes.byref(msg))

    def _popup(self, hwnd):
        mode = self.get_mode() if self.get_mode else "normal"
        m = _u.CreatePopupMenu()
        _u.AppendMenuW(m, MF_STRING, _ID_SHOW, "顯示對話球")
        _u.AppendMenuW(m, MF_STRING, _ID_OPEN, "開啟對話")
        _u.AppendMenuW(m, MF_STRING, _ID_SETTINGS, "設定（網頁）")
        _u.AppendMenuW(m, MF_SEPARATOR, 0, None)
        _u.AppendMenuW(m, MF_STRING, _ID_NORMAL, ("● " if mode == "normal" else "　") + "一般模式")
        _u.AppendMenuW(m, MF_STRING, _ID_AMBIENT, ("● " if mode == "ambient" else "　") + "背景模式（淡化）")
        _u.AppendMenuW(m, MF_STRING, _ID_THROUGH, ("● " if mode == "through" else "　") + "不擋滑鼠（可以點到後面的東西）")
        _u.AppendMenuW(m, MF_SEPARATOR, 0, None)
        _u.AppendMenuW(m, MF_STRING, _ID_LARGE, "放大（置中）")
        _u.AppendMenuW(m, MF_STRING, _ID_SMALL, "縮小")
        _u.AppendMenuW(m, MF_SEPARATOR, 0, None)
        _u.AppendMenuW(m, MF_STRING, _ID_QUIT, "結束小言對話球")
        pt = _POINT()
        _u.GetCursorPos(ctypes.byref(pt))
        _u.SetForegroundWindow(hwnd)
        _u.TrackPopupMenu(m, TPM_RIGHTBUTTON, pt.x, pt.y, 0, hwnd, None)
        _u.PostMessageW(hwnd, 0, 0, 0)
        _u.DestroyMenu(m)

    def _on_cmd(self, cid):
        if cid == _ID_OPEN:
            self._safe(self.on_open)
        elif cid == _ID_SHOW:
            self._safe(self.on_show)
        elif cid == _ID_SETTINGS:
            self._safe(self.on_settings)
        elif cid == _ID_NORMAL:
            self._safe(lambda: self.on_set_mode("normal"))
        elif cid == _ID_AMBIENT:
            self._safe(lambda: self.on_set_mode("ambient"))
        elif cid == _ID_THROUGH:
            self._safe(lambda: self.on_set_mode("through"))
        elif cid == _ID_LARGE:
            self._safe(lambda: self.on_resize("large"))
        elif cid == _ID_SMALL:
            self._safe(lambda: self.on_resize("small"))
        elif cid == _ID_QUIT:
            self._safe(self.on_quit)

    def _safe(self, fn):
        try:
            fn()
        except Exception:  # noqa: BLE001 — a UI callback must never kill the tray loop
            pass

    def stop(self):
        try:
            if self._nid is not None:
                _s.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
            if self._hwnd:
                _u.DestroyWindow(self._hwnd)
        except Exception:  # noqa: BLE001
            pass
