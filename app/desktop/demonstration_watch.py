"""See what the owner does INSIDE a window while they demonstrate (2026-11-07).

Owner: 「他會記錄使用者的步驟學習」, after Grok Bot's teach-by-demonstration. The
window-level recorder knew 「Chrome, then Excel」 and nothing about the form filled
in between, so a demonstration could never be done again.

What is observed, only between an explicit start and stop:
- where a left click landed (a low-level mouse hook that notes the point and
  nothing else; clicks another program injected - 小言's own - are ignored), then
  accessibility says what is there: a button / link / tab / item by its NAME;
- a field the owner clicked into is read once when they leave it (its value, never
  a password field, never a value that looks like a secret);
- Enter, by polling that one key (no keyboard hook: no other key is ever seen);
- the address of the browser in front, every ~1.5 s (scheme, host and path only).

Nothing is captured from 小言's own windows (the orb and its panel run in python),
nor from the taskbar. All COM work happens on the one worker thread.
"""
from __future__ import annotations

import logging
import queue
import sys
import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

_POLL_S = 0.04
_ADDRESS_EVERY_S = 1.5
_OWN_PROCESSES = {"python.exe", "pythonw.exe"}
_SHELL_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW"}
_BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe"}
# What a click is FOR. A click on text inside a button lands on the text; the walk up
# finds the button. A click on empty page lands on nothing worth keeping.
_PRESSABLE = {"button", "link", "menuitem", "tabitem", "listitem", "checkbox", "radio",
              "splitbutton", "treeitem", "dataitem", "headeritem", "combobox"}
_FIELDS = {"edit", "combobox"}
_ADDRESS_NAMES = ("網址與搜尋列", "網址列", "Address and search bar", "Address bar")


def page_address(url: str) -> str:
    """Scheme, host and path: a search query or a token in the address is the owner's."""
    try:
        parts = urlsplit(str(url or "").strip())
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def interpret(element: Optional[dict]) -> Optional[dict]:
    """What a click on this element means, or None (pure; `element` describes the
    clicked control after walking up to the nearest named, pressable one)."""
    if not element:
        return None
    if str(element.get("process") or "").lower() in _OWN_PROCESSES:
        return None
    if element.get("window_class") in _SHELL_CLASSES:
        return None
    role, name = str(element.get("role") or ""), " ".join(str(element.get("name") or "").split())
    if role in _FIELDS:
        if element.get("is_password") or any(word in name for word in _ADDRESS_NAMES):
            return None
        return {"field": True, "role": role, "target_name": name}
    if role in _PRESSABLE and name:
        return {"do": "click", "role": role, "target_name": name}
    return None


class Watcher:
    """Hook + worker. `act(action, window)` receives each observed action."""

    def __init__(self, act: Callable[[dict, Optional[dict]], Any], *,
                 include_injected: bool = False):
        self._act = act
        self._include_injected = include_injected
        self._clicks: "queue.Queue[tuple[int, int]]" = queue.Queue(maxsize=200)
        self._stop = threading.Event()
        self._hook_thread: Optional[threading.Thread] = None
        self._hook_tid = 0
        self._worker: Optional[threading.Thread] = None
        self._field: Optional[dict] = None          # the field the owner is in
        self._address: dict[int, str] = {}

    # ── lifecycle ──
    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        self._stop.clear()
        self._hook_thread = threading.Thread(target=self._hook_loop, daemon=True,
                                             name="xiaoyan-demo-clicks")
        self._hook_thread.start()
        self._worker = threading.Thread(target=self._work, daemon=True, name="xiaoyan-demo-watch")
        self._worker.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._hook_tid:
            try:
                import ctypes

                ctypes.windll.user32.PostThreadMessageW(self._hook_tid, 0x0012, 0, 0)   # WM_QUIT
            except Exception:  # noqa: BLE001
                pass
        for thread in (self._worker, self._hook_thread):
            if thread is not None:
                thread.join(timeout=3.0)

    # ── the mouse hook: notes a point, nothing else ──
    def _hook_loop(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32

        class _MSLL(ctypes.Structure):
            _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD),
                        ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t)]

        proc_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, proc_type, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        # A module handle is 64 bits; the default int restype cut it to 32 and the hook
        # was refused (measured: 0x7ff77cad0000 read as 0x7cad0000).
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        def _on_mouse(code, wparam, lparam):
            if code >= 0 and wparam == 0x0201:                 # WM_LBUTTONDOWN
                info = ctypes.cast(lparam, ctypes.POINTER(_MSLL)).contents
                injected = bool(info.flags & 0x1)               # LLMHF_INJECTED
                if self._include_injected or not injected:
                    try:
                        self._clicks.put_nowait((int(info.pt.x), int(info.pt.y)))
                    except queue.Full:
                        pass
            return user32.CallNextHookEx(None, code, wparam, lparam)

        callback = proc_type(_on_mouse)
        self._hook_tid = int(kernel32.GetCurrentThreadId())
        hook = user32.SetWindowsHookExW(14, callback, kernel32.GetModuleHandleW(None), 0)   # WH_MOUSE_LL
        if not hook:
            logger.warning("demonstration: mouse hook unavailable (error %s)", kernel32.GetLastError())
            return
        msg = wintypes.MSG()
        try:
            while not self._stop.is_set() and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            user32.UnhookWindowsHookEx(hook)

    # ── the worker: everything that asks accessibility ──
    def _work(self) -> None:
        import ctypes

        get_key = ctypes.windll.user32.GetAsyncKeyState
        enter_down = False
        next_address = 0.0
        try:
            from app.browser import windows_uia_bridge as bridge

            iuia = bridge._uia()
        except Exception as exc:  # noqa: BLE001 - no accessibility: window steps only
            logger.warning("demonstration: accessibility unavailable (%s)", type(exc).__name__)
            return
        get_key(0x0D)                                       # an Enter before watching is not one
        while not self._stop.wait(_POLL_S):
            try:
                while True:
                    try:
                        x, y = self._clicks.get_nowait()
                    except queue.Empty:
                        break
                    self._on_click(bridge, iuia, x, y)
                state = get_key(0x0D)                          # VK_RETURN only
                down = bool(state & 0x8000)
                # The low bit says it went down since the last look: a quick press falls
                # between two looks (measured: a sent Enter was missed every time).
                if (down or state & 0x1) and not enter_down:
                    self._on_enter(bridge, iuia)
                enter_down = down
                if self._field is not None and time.monotonic() >= self._field.get("read_at", 0.0):
                    # Kept as it is typed: a search box Enter submits may be empty by
                    # the time the key is seen.
                    self._field["read_at"] = time.monotonic() + 0.3
                    now = bridge._field_value(self._field["element"])
                    if now:
                        self._field["last"] = now
                if time.monotonic() >= next_address:
                    next_address = time.monotonic() + _ADDRESS_EVERY_S
                    self._on_address(bridge)
            except Exception:  # noqa: BLE001 - one bad read must not end the watching
                logger.debug("demonstration watch tick failed", exc_info=True)
        try:
            self._leave_field(bridge)
        except Exception:  # noqa: BLE001
            pass

    def _window(self, handle: int) -> dict:
        from app.desktop.drivers import windows_uia

        try:
            return windows_uia.window_info(handle) if handle else {}
        except Exception:  # noqa: BLE001
            return {}

    def _describe(self, bridge, iuia, x: int, y: int) -> Optional[dict]:
        from comtypes.gen.UIAutomationClient import tagPOINT  # type: ignore

        node = iuia.ElementFromPoint(tagPOINT(int(x), int(y)))
        if node is None:
            return None
        walker = iuia.ControlViewWalker
        found = None
        for _ in range(7):
            if node is None:
                break
            role = bridge._CONTROLTYPE_ROLE.get(int(node.CurrentControlType or 0), "")
            name = str(node.CurrentName or "").strip()
            if role in _FIELDS or (role in _PRESSABLE and name):
                found = (node, role, name)
                break
            node = walker.GetParentElement(node)
        if found is None:
            return None
        node, role, name = found
        handle = bridge._owning_window(node)
        window = self._window(handle)
        return {"element": node, "role": role, "name": name, "handle": handle,
                "window": window, "process": window.get("process_name", ""),
                "window_class": window.get("class_name", ""),
                "is_password": bool(getattr(node, "CurrentIsPassword", False))}

    def _on_click(self, bridge, iuia, x: int, y: int) -> None:
        described = self._describe(bridge, iuia, x, y)
        meaning = interpret(described)
        if meaning is None:
            return
        if self._field is not None and described and not iuia.CompareElements(
                self._field["element"], described["element"]):
            self._leave_field(bridge)
        if meaning.get("field"):
            if self._field is None:
                self._field = {"element": described["element"], "name": meaning["target_name"],
                               "role": meaning["role"], "window": described["window"],
                               "before": bridge._field_value(described["element"])}
            return
        self._act(meaning, described["window"])

    def _leave_field(self, bridge) -> None:
        field, self._field = self._field, None
        if not field:
            return
        value = bridge._field_value(field["element"]) or field.get("last", "")
        if value and value != field.get("before"):
            self._act({"do": "type", "target_name": field["name"] or "欄位", "role": field["role"],
                       "example": value}, field["window"])

    def _on_enter(self, bridge, iuia) -> None:
        try:
            focused = iuia.GetFocusedElement()
            handle = bridge._owning_window(focused) if focused else 0
        except Exception:  # noqa: BLE001
            focused, handle = None, 0
        window = self._window(handle)
        if str(window.get("process_name") or "").lower() in _OWN_PROCESSES:
            return                              # 「好了」 typed into 小言's own panel
        if self._field is None and focused is not None:
            # The focused element can vanish as Enter submits (UIA_E_ELEMENTNOTAVAILABLE);
            # the Enter itself is still the owner's step and is kept.
            try:
                role = bridge._CONTROLTYPE_ROLE.get(int(focused.CurrentControlType or 0), "")
                name = str(focused.CurrentName or "").strip()
                secret = bool(focused.CurrentIsPassword)
            except Exception:  # noqa: BLE001
                role, name, secret = "", "", True
            if role in _FIELDS and not any(w in name for w in _ADDRESS_NAMES) and not secret:
                self._field = {"element": focused, "name": name, "role": role,
                               "window": window, "before": ""}
        self._leave_field(bridge)
        self._act({"do": "key", "key": "Enter"}, window)

    def _on_address(self, bridge) -> None:
        import ctypes

        handle = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        window = self._window(handle)
        if str(window.get("process_name") or "").lower() not in _BROWSERS:
            return
        read = bridge.address_bar_url(handle)
        address = page_address(read.get("url", "")) if read.get("ok") else ""
        if not address or self._address.get(handle) == address:
            return
        self._address[handle] = address
        self._act({"do": "open", "url": address}, window)
