"""macOS desktop worker — the per-OS driver layer for desktop commands on Mac.

Same command contract + return shape as the Windows `worker` (so the loop / tools /
UI treat both uniformly); `desktop.service` picks this one on darwin. AppleScript-based
(built-ins only). Commands that need the macOS Accessibility API tree (generic control-text
snapshot, ref-based click, set_text) are reported honestly as not-yet-implemented rather than
faked — the AX backend is a later increment (see docs/MAC_PORT.md).
"""

from __future__ import annotations

import datetime
import threading
import time
from typing import Optional

from app import paths
from app.desktop.drivers import macos
from app.logging_setup import get_logger

logger = get_logger("app.desktop.macos_worker")

_LOCK = threading.RLock()


def available() -> bool:
    return macos.available()


def _accessibility_error(err: str) -> bool:
    e = (err or "").lower()
    return ("not allowed" in e or "assistive" in e or "-1719" in e
            or "accessibility" in e or "1002" in e)


def _err_shape(err: str, default_type: str) -> dict:
    if _accessibility_error(err):
        return {"success": False, "error_type": "accessibility_permission_needed",
                "error_message": "需要在『系統設定 → 隱私權與安全性 → 輔助使用』允許小言控制電腦"}
    return {"success": False, "error_type": default_type, "error_message": err or default_type}


def _get_active_window(_payload: dict) -> dict:
    r = macos.get_frontmost()
    if not r.get("ok"):
        return _err_shape(r.get("error", ""), "no_foreground_window")
    return {"success": True, "app_name": r["app_name"], "title": r.get("title", ""),
            "process_name": r["app_name"],
            "observed_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}


def _list_windows(payload: dict) -> dict:
    r = macos.list_windows(max_windows=payload.get("max_windows", 60))
    if not r.get("ok"):
        return _err_shape(r.get("error", ""), "list_windows_failed")
    return {"success": True, "windows": r["windows"], "count": len(r["windows"])}


def _open_app(payload: dict) -> dict:
    name = payload.get("app_name", "")
    app = macos.resolve_app(name)
    r = macos.open_app(app)
    if not r.get("ok"):
        return {"success": False, "error_type": "unknown_app",
                "error_message": f"打不開這個程式：{name}（{r.get('error','')}）"}
    # verify it reached the foreground
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        time.sleep(0.3)
        fg = macos.get_frontmost()
        if fg.get("ok") and app.lower() in (fg.get("app_name", "").lower()):
            return {"success": True, "window": {"app_name": fg["app_name"], "title": fg.get("title", "")},
                    "app_name": name}
    return {"success": True, "app_name": name, "note": "launched_but_focus_uncertain"}


def _focus_window(payload: dict) -> dict:
    target = payload.get("app_name") or payload.get("title") or ""
    app = macos.resolve_app(target)
    r = macos.activate_app(app)
    if not r.get("ok"):
        return _err_shape(r.get("error", ""), "window_not_found")
    time.sleep(0.3)
    fg = macos.get_frontmost()
    verified = fg.get("ok") and app.lower() in fg.get("app_name", "").lower()
    return {"success": True, "verified": bool(verified),
            "window": {"app_name": fg.get("app_name", ""), "title": fg.get("title", "")}}


def _bring_to_front(payload: dict) -> dict:
    res = _focus_window(payload)
    if res.get("success"):
        fg = macos.get_frontmost()
        res["foreground"] = bool(fg.get("ok"))
        res["window_title"] = fg.get("title", "")
        res["process"] = fg.get("app_name", "")
    return res


def _type_text(payload: dict) -> dict:
    text = payload.get("text", "")
    r = macos.type_text(text)
    if not r.get("ok"):
        return _err_shape(r.get("error", ""), "type_failed")
    # AppleScript keystroke dispatches to the focused control; we cannot read arbitrary
    # control text back without the AX tree, so we DON'T claim verified (honest).
    return {"success": True, "chars_sent": len(text), "verified": False,
            "verification_evidence": [], "note": "keystroke_dispatched_unverified"}


def _press_key(payload: dict) -> dict:
    key = payload.get("key", "")
    r = macos.press_key(key)
    if r.get("unknown"):
        return {"success": False, "error_type": "unknown_key",
                "error_message": f"不認得這個按鍵：{key}"}
    if not r.get("ok"):
        return _err_shape(r.get("error", ""), "press_key_failed")
    return {"success": True, "key": key, "verified": False}


def _screenshot(_payload: dict) -> dict:
    paths.ensure_dirs()
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out = paths.ARTIFACTS_PATH / f"screenshot_{stamp}.png"
    r = macos.screenshot(str(out))
    if not r.get("ok") or not out.exists():
        return _err_shape(r.get("error", ""), "screenshot_failed")
    # NOT artifact_id: this is a filename, and the artifact store had never
    # seen it. Reporting it as an id made both the loop and the fast route
    # believe registration had happened, so they skipped it and the envelope
    # then dropped an id nothing could resolve — a screenshot the user was
    # told had been taken, with no way to look at it.
    return {"success": True, "filename": out.name, "local_path": str(out),
            "mime": "image/png", "bytes": out.stat().st_size}


def _click_at(payload: dict) -> dict:
    """座標點擊(cliclick)。沒裝 cliclick → 誠實回報要怎麼補,不假裝點了。"""
    try:
        x, y = int(payload.get("x")), int(payload.get("y"))
    except (TypeError, ValueError):
        return {"success": False, "error_type": "missing_coordinates",
                "error_message": "缺少點擊座標 x/y"}
    r = macos.click_at(x, y)
    if r.get("unavailable"):
        return {"success": False, "error_type": "coordinate_click_unavailable",
                "error_message": "座標點擊需要 cliclick，請在終端機執行：brew install cliclick"}
    if not r.get("ok"):
        return _err_shape(r.get("error", ""), "click_failed")
    # 座標點擊本身無法驗證命中目標(交給呼叫端下一步觀察畫面),誠實不宣稱 verified
    return {"success": True, "x": x, "y": y, "verified": False,
            "note": "coordinate_click_dispatched_unverified"}


def _not_implemented(name: str):
    def handler(_payload: dict) -> dict:
        return {"success": False, "error_type": "not_implemented_on_macos",
                "error_message": f"{name} 在 macOS 版尚未支援(需 Accessibility 元素樹,後續增量)"}
    return handler


_COMMANDS = {
    "get_active_window": _get_active_window,
    "list_windows": _list_windows,
    "open_app": _open_app,
    "focus_window": _focus_window,
    "bring_to_front": _bring_to_front,
    "type_text": _type_text,
    "press_key": _press_key,
    "screenshot": _screenshot,
    "click_at": _click_at,          # 座標點擊(cliclick),供 vision 流程使用
    # 需要 macOS Accessibility 元素樹,尚未實作(誠實回報,不假裝):
    "snapshot": _not_implemented("視窗元素快照"),
    "set_text": _not_implemented("設定欄位文字"),
    "click": _not_implemented("元素點擊"),
    "list_apps": _not_implemented("已安裝程式清單"),
    "restore_foreground": _not_implemented("還原前景視窗"),
}


def execute(command: str, payload: Optional[dict] = None) -> dict:
    handler = _COMMANDS.get(command)
    if handler is None:
        return {"success": False, "error_type": "unknown_command",
                "error_message": f"未知的桌面指令：{command}"}
    with _LOCK:
        try:
            return handler(payload or {})
        except Exception as e:  # noqa: BLE001 — desktop worker must never crash the loop
            logger.error("macos desktop command %s failed: %s: %s", command, type(e).__name__, e)
            return {"success": False, "error_type": "desktop_error",
                    "error_message": f"{type(e).__name__}: {e}"}
