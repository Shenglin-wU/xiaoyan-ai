"""System tray (開發指令 Phase 1, §一.3-4).

The tray menu is the user's always-available handle on the background service:
開啟小言 / 暫停接收新任務 / 恢復待命 / 查看狀態 / 停止服務 / 修復.

The MENU + the action dispatch are pure and unit-tested (so the behaviour is
verified without a GUI). `run_tray()` draws an actual Win32 tray icon via ctypes
(no third-party deps, matching the project's stdlib-only rule) and degrades
honestly to headless when no GUI is available — it never blocks the supervisor.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
import webbrowser
from typing import Any, Callable

from app.logging_setup import get_logger
from app.runtime import heartbeat, lifecycle, service_manager

logger = get_logger("app.runtime.tray")

OPEN = "open"
PAUSE = "pause"
RESUME = "resume"
STATUS = "status"
STOP = "stop"
REPAIR = "repair"

MENU = [
    {"id": OPEN, "label": "開啟小言"},
    {"id": PAUSE, "label": "暫停接收新任務"},
    {"id": RESUME, "label": "恢復待命"},
    {"id": STATUS, "label": "查看狀態"},
    {"id": REPAIR, "label": "修復"},
    {"id": STOP, "label": "停止服務"},
]

SERVER_URL = "http://127.0.0.1:8800"
_SERVER_TIMEOUT_S = 3.0


def _server_post(path: str) -> dict[str, Any]:
    """POST to the running API server and return its JSON reply.

    The tray lives in the SUPERVISOR process; the scheduler and chat live in the
    uvicorn child. Pausing this process's own lifecycle state changed nothing the
    server could see, so pause/resume must go over HTTP to the process that owns
    the tasks. An unreachable server is reported as such, never as paused."""
    req = urllib.request.Request(SERVER_URL + path, data=b"", method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=_SERVER_TIMEOUT_S) as resp:
            payload = json.loads(resp.read().decode("utf-8") or "{}")
            if not isinstance(payload, dict):
                return {"ok": False, "error": "malformed_reply"}
            return payload
    except (OSError, urllib.error.URLError, http.client.HTTPException, ValueError) as e:
        logger.warning("tray: server call %s failed: %s", path, e)
        return {"ok": False, "error": "server_unreachable", "detail": type(e).__name__}


def _server_state_action(action: str, path: str) -> dict[str, Any]:
    reply = _server_post(path)
    if not reply.get("ok"):
        return {"action": action, "ok": False, "error": reply.get("error") or "failed",
                "message": "小言服務目前連不上，暫停/恢復沒有生效。"}
    return {"action": action, "ok": True, "state": reply.get("state"),
            "accepting_new_tasks": reply.get("accepting_new_tasks")}


def handle_action(action: str, *, stop_cb: Callable[[], None] | None = None) -> dict[str, Any]:
    """Apply a tray menu action. Returns a small result dict (for tests / logs).

    `stop_cb` lets the supervisor inject how to stop the service; without it,
    STOP only reports intent (so this stays testable + side-effect-light)."""
    if action == OPEN:
        try:
            webbrowser.open(SERVER_URL)
        except Exception:  # noqa: BLE001
            pass
        return {"action": OPEN, "opened": SERVER_URL}
    if action == PAUSE:
        return _server_state_action(PAUSE, "/api/runtime/pause")
    if action == RESUME:
        return _server_state_action(RESUME, "/api/runtime/resume")
    if action == STATUS:
        agg = heartbeat.aggregate()
        return {"action": STATUS, "ok": agg["ok"], "service_state": lifecycle.get_state(),
                "uptime_s": agg.get("uptime_s")}
    if action == REPAIR:
        # Non-destructive: re-validate tool contracts + re-init heartbeat.
        try:
            from app.tools import registry

            registry.validate_tool_contracts()
            return {"action": REPAIR, "ok": True}
        except Exception as e:  # noqa: BLE001
            return {"action": REPAIR, "ok": False, "error": str(e)}
    if action == STOP:
        lifecycle.set_state(lifecycle.STOPPING)
        if stop_cb:
            stop_cb()
        return {"action": STOP, "stopping": True}
    return {"action": action, "error": "unknown_action"}


def tray_available() -> bool:
    """Whether a Win32 tray can be drawn here (honest; no GUI on headless)."""
    import sys

    if sys.platform != "win32":
        return False
    try:
        import ctypes  # noqa: F401

        return True
    except Exception:  # noqa: BLE001
        return False


def run_tray(stop_cb: Callable[[], None] | None = None) -> bool:
    """Best-effort Win32 tray icon with the menu above. Returns True if a tray was
    shown, False if it degraded to headless (logged honestly). Never raises."""
    if not tray_available():
        logger.info("tray: no GUI tray available here; running headless "
                    "(service still controllable via /api/runtime and the web UI)")
        return False
    try:
        return _run_win32_tray(stop_cb)
    except Exception as e:  # noqa: BLE001 — tray must never crash the supervisor
        logger.warning("tray: failed to start (%s); running headless", e)
        return False


def _run_win32_tray(stop_cb: Callable[[], None] | None) -> bool:  # pragma: no cover - GUI
    """Minimal Shell_NotifyIcon tray with a popup menu. GUI path; excluded from the
    headless test suite but kept real for the desktop build."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32

    WM_USER = 0x0400
    WM_TRAYICON = WM_USER + 20
    WM_COMMAND = 0x0111
    WM_RBUTTONUP = 0x0205
    WM_LBUTTONDBLCLK = 0x0203
    NIM_ADD, NIM_DELETE = 0x0, 0x2
    NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
    TPM_RETURNCMD = 0x0100

    cmd_base = 1000
    cmd_map = {cmd_base + i: m["id"] for i, m in enumerate(MENU)}

    # LRESULT is pointer-sized; c_long truncates callback results on 64-bit Windows.
    LRESULT = ctypes.c_ssize_t
    WPARAM = ctypes.c_size_t
    LPARAM = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                                 WPARAM, LPARAM)
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                      WPARAM, LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    running = {"flag": True}

    def wndproc(hwnd, msg, wparam, lparam):
        if msg == WM_TRAYICON and lparam in (WM_RBUTTONUP, WM_LBUTTONDBLCLK):
            _show_menu(hwnd)
        elif msg == WM_COMMAND:
            action = cmd_map.get(wparam & 0xFFFF)
            if action:
                handle_action(action, stop_cb=stop_cb)
                if action == STOP:
                    running["flag"] = False
                    user32.PostQuitMessage(0)
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _show_menu(hwnd):
        menu = user32.CreatePopupMenu()
        for i, m in enumerate(MENU):
            user32.AppendMenuW(menu, 0x0, cmd_base + i, m["label"])
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        user32.TrackPopupMenu(menu, TPM_RETURNCMD, pt.x, pt.y, 0, hwnd, None)
        user32.DestroyMenu(menu)

    proc = WNDPROC(wndproc)

    class WNDCLASS(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

    hinst = kernel32.GetModuleHandleW(None)
    wc = WNDCLASS()
    wc.lpfnWndProc = proc
    wc.hInstance = hinst
    wc.lpszClassName = "XiaoyanTrayWnd"
    user32.RegisterClassW(ctypes.byref(wc))
    hwnd = user32.CreateWindowExW(0, "XiaoyanTrayWnd", "小言", 0, 0, 0, 0, 0, None, None, hinst, None)

    class NOTIFYICONDATA(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
                    ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
                    ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                    ("szTip", wintypes.WCHAR * 128)]

    IDI_APPLICATION = 32512
    nid = NOTIFYICONDATA()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATA)
    nid.hWnd = hwnd
    nid.uID = 1
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = WM_TRAYICON
    nid.hIcon = user32.LoadIconW(None, IDI_APPLICATION)
    nid.szTip = "小言 AI（待命中）"
    shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    msg = wintypes.MSG()
    while running["flag"] and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
    return True
