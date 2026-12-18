"""Win32 per-pixel-alpha window painting for the orb (ctypes only, no deps).

`UpdateLayeredWindow` lets us paint a smooth, anti-aliased PIL image with real
per-pixel transparency (no colour-key halo) and also enables true mouse
click-through (WS_EX_TRANSPARENT). Applied to a Tk top-level via its GA_ROOT HWND.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from PIL import Image, ImageChops

# Windows-only (UpdateLayeredWindow). On macOS/Linux this module imports cleanly but every
# entry point no-ops, so the orb can fall back to a plain Tk window instead of crashing.
_AVAILABLE = sys.platform == "win32"
_u = ctypes.windll.user32 if _AVAILABLE else None
_g = ctypes.windll.gdi32 if _AVAILABLE else None

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_APPWINDOW = 0x00040000
ULW_ALPHA = 0x00000002
GA_ROOT = 2


def available() -> bool:
    return _AVAILABLE


if _AVAILABLE:
    _u.GetAncestor.restype = wintypes.HWND
    _u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _GWL = _u.GetWindowLongPtrW
    _SWL = _u.SetWindowLongPtrW
    _GWL.restype = ctypes.c_ssize_t
    _GWL.argtypes = [wintypes.HWND, ctypes.c_int]
    _SWL.restype = ctypes.c_ssize_t
    _SWL.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
else:
    _GWL = _SWL = None


class _BLEND(ctypes.Structure):
    _fields_ = [("op", ctypes.c_byte), ("fl", ctypes.c_byte),
                ("alpha", ctypes.c_byte), ("af", ctypes.c_byte)]


class _PT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _SZ(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class _BIH(ctypes.Structure):
    _fields_ = [("s", wintypes.DWORD), ("w", wintypes.LONG), ("h", wintypes.LONG),
                ("p", wintypes.WORD), ("bc", wintypes.WORD), ("c", wintypes.DWORD),
                ("si", wintypes.DWORD), ("xp", wintypes.LONG), ("yp", wintypes.LONG),
                ("cu", wintypes.DWORD), ("ci", wintypes.DWORD)]


# 64-bit-safe signatures. WITHOUT these, ctypes' default c_int return/arg TRUNCATES
# 64-bit GDI/USER handles (HDC/HBITMAP/HWND) → corrupt handles → 不定時 GDI 崩潰/當機.
if _AVAILABLE:
    _u.GetDC.restype = wintypes.HDC
    _u.GetDC.argtypes = [wintypes.HWND]
    _u.ReleaseDC.restype = ctypes.c_int
    _u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _g.CreateCompatibleDC.restype = wintypes.HDC
    _g.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _g.CreateDIBSection.restype = wintypes.HBITMAP
    _g.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    _g.SelectObject.restype = wintypes.HGDIOBJ
    _g.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _g.DeleteObject.restype = wintypes.BOOL
    _g.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _g.DeleteDC.restype = wintypes.BOOL
    _g.DeleteDC.argtypes = [wintypes.HDC]
    _u.UpdateLayeredWindow.restype = wintypes.BOOL
    _u.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(_PT),
                                       ctypes.POINTER(_SZ), wintypes.HDC, ctypes.POINTER(_PT),
                                       wintypes.DWORD, ctypes.POINTER(_BLEND), wintypes.DWORD]


def root_hwnd(tk_window) -> int:
    """Real top-level HWND for a Tk window (winfo_id returns a child)."""
    if not _AVAILABLE:
        return 0
    return _u.GetAncestor(tk_window.winfo_id(), GA_ROOT)


def make_layered(hwnd: int) -> None:
    if not _AVAILABLE:
        return
    # 注意:不要在這裡加 WS_EX_NOACTIVATE —— 對 layered + topmost 的浮球加上它會造成 z-order/
    # 繪製閃爍(使用者:打開小言黑框一閃一閃)。防止搶焦點改在別處(被動聚焦),不動這裡。
    ex = _GWL(hwnd, GWL_EXSTYLE) | WS_EX_LAYERED | WS_EX_TOOLWINDOW
    _SWL(hwnd, GWL_EXSTYLE, ex)


def set_clickthrough(hwnd: int, on: bool) -> None:
    if not _AVAILABLE:
        return
    ex = _GWL(hwnd, GWL_EXSTYLE)
    ex = (ex | WS_EX_TRANSPARENT) if on else (ex & ~WS_EX_TRANSPARENT)
    _SWL(hwnd, GWL_EXSTYLE, ex)


def make_activatable(hwnd: int) -> None:
    """把對話面板改成『可拿鍵盤焦點』(輸入框才有游標、打得了字),但**不進工作列**。

    取得焦點只需要清掉 WS_EX_NOACTIVATE(和 TRANSPARENT 讓它點得到);工作列/Alt-Tab 的
    出現與否是 TOOLWINDOW / APPWINDOW 決定的、跟焦點無關。之前多清了 TOOLWINDOW、又加了
    APPWINDOW → 面板被強制放進工作列(使用者:打開小言工作列多一個 python/tk 圖示)。
    改成保留 TOOLWINDOW、確保沒有 APPWINDOW → 面板可聚焦但不佔工作列。"""
    if not _AVAILABLE or not hwnd:
        return
    ex = _GWL(hwnd, GWL_EXSTYLE)
    ex &= ~WS_EX_NOACTIVATE     # 允許取得 OS 鍵盤焦點 → 游標會顯示
    ex &= ~WS_EX_TRANSPARENT    # 不穿透 → 點得到、打得到字
    ex |= WS_EX_TOOLWINDOW      # 保持工具視窗 → 不出現在工作列 / Alt-Tab
    ex &= ~WS_EX_APPWINDOW      # 移除強制工作列按鈕(面板跑進工作列的元兇)
    _SWL(hwnd, GWL_EXSTYLE, ex)


def premultiplied_bgra(img: Image.Image) -> bytes:
    """PIL RGBA → premultiplied BGRA bytes for UpdateLayeredWindow."""
    r, g, b, a = img.split()
    return Image.merge("RGBA", (ImageChops.multiply(b, a), ImageChops.multiply(g, a),
                                ImageChops.multiply(r, a), a)).tobytes("raw", "RGBA")


def paint(hwnd: int, bgra: bytes, w: int, h: int, alpha: int = 255) -> int:
    """Push a premultiplied-BGRA bitmap to the layered window. Hardened: NULL guards,
    size guard (no memmove overflow), and try/finally so GDI objects are ALWAYS freed
    (a leak would eventually exhaust GDI → CreateDIBSection NULL → crash)."""
    if not hwnd or len(bgra) != w * h * 4:           # size mismatch → never memmove out of bounds
        return 0
    hs = _u.GetDC(None)
    if not hs:
        return 0
    hdc = _g.CreateCompatibleDC(hs)
    hb = None
    try:
        if not hdc:
            return 0
        bi = _BIH()
        bi.s = ctypes.sizeof(bi)
        bi.w = w
        bi.h = -h                                    # top-down
        bi.p = 1
        bi.bc = 32
        bi.c = 0
        ppv = ctypes.c_void_p()
        hb = _g.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(ppv), None, 0)
        if not hb or not ppv.value:                  # GDI exhausted → bail (don't memmove NULL)
            return 0
        ctypes.memmove(ppv, bgra, len(bgra))
        old = _g.SelectObject(hdc, hb)
        sz = _SZ(w, h)
        sp = _PT(0, 0)
        bl = _BLEND(0, 0, alpha & 0xFF, 1)           # AC_SRC_OVER, AC_SRC_ALPHA
        ok = _u.UpdateLayeredWindow(hwnd, hs, None, ctypes.byref(sz),
                                    hdc, ctypes.byref(sp), 0, ctypes.byref(bl), ULW_ALPHA)
        _g.SelectObject(hdc, old)
        return ok
    finally:
        if hb:
            _g.DeleteObject(hb)
        _g.DeleteDC(hdc)
        _u.ReleaseDC(None, hs)
