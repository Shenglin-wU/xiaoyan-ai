"""Which window is this, really: HWND + process id + process creation time + executable.

A window handle alone is not an identity (production window-selection audit, 2026-11-30):
the system hands a closed window's number to a new one, a process id is reused the same way,
and every Chrome window is 「chrome.exe」. A window is the SAME window only while all four
still hold; a consequential action is never sent to a window whose four cannot be read.

Reading only. The system calls sit behind `SYSTEM` so tests bring their own windows and
processes - nothing here starts, focuses or touches a window.
"""

from __future__ import annotations

import sys
from dataclasses import asdict, dataclass
from typing import Any, Optional

_BROWSERS = ("chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "vivaldi.exe", "opera.exe")


@dataclass(frozen=True)
class WindowIdentity:
    hwnd: str
    pid: int = 0
    created: int = 0          # the process's creation time as the system gives it (0 = not read)
    exe: str = ""             # the executable's full path, lower case ("" = not read)

    @property
    def complete(self) -> bool:
        return bool(self.hwnd and self.pid and self.created and self.exe)

    @property
    def is_browser(self) -> bool:
        return self.exe.replace("/", "\\").rsplit("\\", 1)[-1] in _BROWSERS

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: Optional[dict]) -> Optional["WindowIdentity"]:
        if not isinstance(d, dict) or not d.get("hwnd"):
            return None
        try:
            return WindowIdentity(str(d["hwnd"]), int(d.get("pid") or 0), int(d.get("created") or 0),
                                  str(d.get("exe") or "").lower())
        except (TypeError, ValueError):
            return None


class System:
    """The real machine. Every method reads; none acts."""

    def window(self, hwnd: str) -> Optional[dict]:
        """{process_id, process_path, title} of a window that exists, else None."""
        if sys.platform != "win32":
            return None
        try:
            import ctypes

            from app.desktop.drivers import windows_uia as wd

            h = int(hwnd)
            if not h or not ctypes.windll.user32.IsWindow(h):
                return None
            return wd.window_info(h)
        except Exception:  # noqa: BLE001 - not readable is 「not known」, said as that
            return None

    def process_created(self, pid: int) -> int:
        """The process's creation time (FILETIME as one number); 0 when it cannot be read."""
        if sys.platform != "win32" or not pid:
            return 0
        try:
            import ctypes
            from ctypes import wintypes

            k = ctypes.windll.kernel32
            k.OpenProcess.restype = wintypes.HANDLE
            k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            h = k.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return 0
            try:
                made, gone, kern, user = (wintypes.FILETIME() for _ in range(4))
                k.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
                if not k.GetProcessTimes(h, ctypes.byref(made), ctypes.byref(gone),
                                         ctypes.byref(kern), ctypes.byref(user)):
                    return 0
                return (int(made.dwHighDateTime) << 32) | int(made.dwLowDateTime)
            finally:
                k.CloseHandle.argtypes = (wintypes.HANDLE,)
                k.CloseHandle(h)
        except Exception:  # noqa: BLE001
            return 0


SYSTEM: System = System()


def read(hwnd: str | int | None) -> Optional[WindowIdentity]:
    """The identity of a window that exists now; None when there is no such window. What
    could not be read is left empty - `complete` says whether all four are there."""
    handle = str(hwnd or "").strip()
    if not handle:
        return None
    info = SYSTEM.window(handle)
    if info is None:
        return None
    pid = int(info.get("process_id") or 0)
    return WindowIdentity(handle, pid, int(SYSTEM.process_created(pid) or 0),
                          str(info.get("process_path") or "").lower())


def verify(identity: Optional[WindowIdentity]) -> tuple[bool, str]:
    """Is the window that carries this handle NOW still the one this identity was read from?"""
    if identity is None or not identity.hwnd:
        return False, "no_window"
    now = read(identity.hwnd)
    if now is None:
        return False, "window_gone"
    if not identity.complete or not now.complete:
        return False, "identity_unknowable"
    if now.pid != identity.pid:
        return False, "process_changed"
    if now.created != identity.created:
        return False, "process_restarted"
    if now.exe != identity.exe:
        return False, "executable_changed"
    return True, ""


def same(a: Optional[WindowIdentity], b: Optional[WindowIdentity]) -> bool:
    """Two complete identities that are the same window."""
    return bool(a and b and a.complete and b.complete and a == b)


WHY = {
    "no_window": "沒有要操作的瀏覽器視窗",
    "window_gone": "原本在用的瀏覽器視窗已經關掉了",
    "identity_unknowable": "讀不到那個瀏覽器視窗屬於哪個程式（程序資訊讀不到）",
    "process_changed": "那個視窗代碼現在屬於另一個程式",
    "process_restarted": "瀏覽器重新啟動過，已經不是原本那個視窗",
    "executable_changed": "那個視窗現在是另一個程式的",
}


def why(reason: str) -> str:
    return WHY.get(reason, "瀏覽器視窗已經不是原本那一個")
