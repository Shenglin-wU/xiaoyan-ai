"""Windows clipboard access via the Win32 API (ctypes — no third-party dep).

Rules (開發指令 §7):
  * read only when the user asks or the current task clearly needs it
  * never monitor the clipboard in the background (we never poll)
  * sensitive content must not be written to ordinary logs (we log only lengths)
  * clear requires confirmation (enforced by the safety policy, not here)
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


@dataclass
class ClipResult:
    ok: bool
    text: str = ""
    available: bool = False
    error_type: str = ""
    error_message: str = ""
    evidence: list = field(default_factory=list)


def available() -> bool:
    return sys.platform in ("win32", "darwin")


def _is_mac() -> bool:
    return sys.platform == "darwin"


# ── macOS backend (pbcopy/pbpaste — 系統內建,不需第三方套件) ──────────────
def _mac_read() -> ClipResult:
    import subprocess

    try:
        out = subprocess.run(["pbpaste"], capture_output=True, timeout=5)
    except Exception as e:  # noqa: BLE001
        return ClipResult(False, error_type="clipboard_read_failed", error_message=str(e))
    text = out.stdout.decode("utf-8", "replace")
    return ClipResult(True, text=text, available=bool(text),
                      evidence=["read"] if text else ["empty"])


def _mac_write(text: str) -> ClipResult:
    import subprocess

    text = text or ""
    try:
        p = subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=5)
    except Exception as e:  # noqa: BLE001
        return ClipResult(False, error_type="clipboard_set_failed", error_message=str(e))
    if p.returncode != 0:
        return ClipResult(False, error_type="clipboard_set_failed", error_message="pbcopy 失敗")
    rb = _mac_read()
    ev = ["written", "readback_match"] if (rb.ok and rb.text == text) else ["written"]
    return ClipResult(True, text=text, available=True, evidence=ev)


def _mac_clear() -> ClipResult:
    res = _mac_write("")
    ok = res.ok
    return ClipResult(ok, text="", available=False,
                      evidence=["cleared"] if ok else [],
                      error_type="" if ok else "clear_unverified")


def _api():
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    u32.OpenClipboard.argtypes = [wintypes.HWND]
    u32.OpenClipboard.restype = wintypes.BOOL
    u32.CloseClipboard.restype = wintypes.BOOL
    u32.EmptyClipboard.restype = wintypes.BOOL
    u32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    u32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    u32.GetClipboardData.argtypes = [wintypes.UINT]
    u32.GetClipboardData.restype = wintypes.HANDLE
    u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    u32.SetClipboardData.restype = wintypes.HANDLE
    k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k32.GlobalAlloc.restype = wintypes.HGLOBAL
    k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    k32.GlobalUnlock.restype = wintypes.BOOL
    return ctypes, u32, k32


def _open(u32, retries: int = 5) -> bool:
    import time

    for _ in range(retries):
        if u32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def read_text() -> ClipResult:
    if not available():
        return ClipResult(False, error_type="clipboard_unsupported",
                          error_message="此平台不支援剪貼簿")
    if _is_mac():
        return _mac_read()
    ctypes, u32, k32 = _api()
    if not _open(u32):
        return ClipResult(False, error_type="clipboard_busy", error_message="剪貼簿暫時無法存取")
    try:
        if not u32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ClipResult(True, text="", available=False, evidence=["no_text_format"])
        handle = u32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ClipResult(True, text="", available=False, evidence=["empty"])
        ptr = k32.GlobalLock(handle)
        if not ptr:
            return ClipResult(False, error_type="clipboard_lock_failed", error_message="無法讀取剪貼簿")
        try:
            text = ctypes.c_wchar_p(ptr).value or ""
        finally:
            k32.GlobalUnlock(handle)
        return ClipResult(True, text=text, available=True, evidence=["read"])
    finally:
        u32.CloseClipboard()


# Formats whose data is not plain memory (GDI handles): Windows makes them again from
# the memory formats saved beside them (a bitmap from its DIB), so they are skipped.
_HANDLE_FORMATS = {2, 3, 9, 14, 0x80, 0x81, 0x82, 0x83, 0x8E}
_SNAPSHOT_LIMIT = 64 * 1024 * 1024


def snapshot():
    """Everything on the clipboard, format by format, so it can be put back exactly
    after 小言 borrows it to paste. None when it cannot be saved whole (too big, busy,
    a format that is not plain memory and has no memory twin)."""
    if not available() or _is_mac():
        return None
    ctypes, u32, k32 = _api()
    u32.EnumClipboardFormats.argtypes = [ctypes.c_uint]
    u32.EnumClipboardFormats.restype = ctypes.c_uint
    k32.GlobalSize.argtypes = [ctypes.c_void_p]
    k32.GlobalSize.restype = ctypes.c_size_t
    if not _open(u32):
        return None
    saved, total = [], 0
    try:
        fmt = u32.EnumClipboardFormats(0)
        while fmt:
            if fmt not in _HANDLE_FORMATS:
                handle = u32.GetClipboardData(fmt)
                if handle:
                    size = int(k32.GlobalSize(handle) or 0)
                    total += size
                    if total > _SNAPSHOT_LIMIT:
                        return None
                    ptr = k32.GlobalLock(handle)
                    if not ptr:
                        return None
                    try:
                        saved.append((fmt, ctypes.string_at(ptr, size)))
                    finally:
                        k32.GlobalUnlock(handle)
            fmt = u32.EnumClipboardFormats(fmt)
        return saved
    finally:
        u32.CloseClipboard()


def put_back(saved, *, what: str = "") -> bool:
    """restore(), tried once more when another program held the clipboard at that moment,
    and said in the log when the owner's clipboard could not be put back: both callers
    ignored the answer, so what the owner had copied was gone without a trace."""
    import logging
    import time

    if saved is None:
        return False
    for attempt in (0, 1):
        if restore(saved):
            return True
        if attempt == 0:
            time.sleep(0.3)
    logging.getLogger(__name__).warning("the owner's clipboard could not be put back (%s)", what or "copy")
    return False


def restore(saved) -> bool:
    """Put back what snapshot() saved (an empty list leaves the clipboard empty)."""
    if saved is None or not available() or _is_mac():
        return False
    ctypes, u32, k32 = _api()
    if not _open(u32):
        return False
    try:
        u32.EmptyClipboard()
        for fmt, data in saved:
            h_mem = k32.GlobalAlloc(GMEM_MOVEABLE, max(1, len(data)))
            if not h_mem:
                return False
            lock = k32.GlobalLock(h_mem)
            if not lock:
                return False
            ctypes.memmove(lock, data, len(data))
            k32.GlobalUnlock(h_mem)
            u32.SetClipboardData(fmt, h_mem)
        return True
    finally:
        u32.CloseClipboard()


def write_text(text: str) -> ClipResult:
    if not available():
        return ClipResult(False, error_type="clipboard_unsupported",
                          error_message="此平台不支援剪貼簿")
    text = text or ""
    if _is_mac():
        return _mac_write(text)
    ctypes, u32, k32 = _api()
    if not _open(u32):
        return ClipResult(False, error_type="clipboard_busy", error_message="剪貼簿暫時無法存取")
    try:
        u32.EmptyClipboard()
        buf = ctypes.create_unicode_buffer(text)         # includes terminating NUL
        size = ctypes.sizeof(buf)
        h_mem = k32.GlobalAlloc(GMEM_MOVEABLE, size)
        if not h_mem:
            return ClipResult(False, error_type="clipboard_alloc_failed", error_message="記憶體配置失敗")
        lock = k32.GlobalLock(h_mem)
        if not lock:
            return ClipResult(False, error_type="clipboard_lock_failed", error_message="無法寫入剪貼簿")
        ctypes.memmove(lock, buf, size)
        k32.GlobalUnlock(h_mem)
        if not u32.SetClipboardData(CF_UNICODETEXT, h_mem):
            return ClipResult(False, error_type="clipboard_set_failed", error_message="設定剪貼簿失敗")
    finally:
        u32.CloseClipboard()
    # Verify by reading back.
    rb = read_text()
    if rb.ok and rb.text == text:
        return ClipResult(True, text=text, available=True, evidence=["written", "readback_match"])
    return ClipResult(True, text=text, available=True, evidence=["written"])


def clear() -> ClipResult:
    if not available():
        return ClipResult(False, error_type="clipboard_unsupported",
                          error_message="此平台不支援剪貼簿")
    if _is_mac():
        return _mac_clear()
    _ctypes, u32, _k32 = _api()
    if not _open(u32):
        return ClipResult(False, error_type="clipboard_busy", error_message="剪貼簿暫時無法存取")
    try:
        u32.EmptyClipboard()
    finally:
        u32.CloseClipboard()
    rb = read_text()
    cleared = not (rb.ok and rb.available and rb.text)
    return ClipResult(cleared, text="", available=False,
                      evidence=["cleared"] if cleared else [],
                      error_type="" if cleared else "clear_unverified",
                      error_message="" if cleared else "未能確認剪貼簿已清空")
