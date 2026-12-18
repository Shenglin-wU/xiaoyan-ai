"""DPI-aware input controller (開發指令 §八).

A thin layer over the mouse/keyboard drivers that makes the process per-monitor
DPI aware first, so Vision-derived SCREEN coordinates click where intended on
scaled / multi-monitor setups. Coordinates passed in are absolute screen pixels.
"""

from __future__ import annotations

from app.desktop import dpi_scaling
from app.desktop.drivers import keyboard, mouse

_aware = {"done": False}


def _ensure_dpi_aware() -> None:
    if not _aware["done"]:
        dpi_scaling.process_dpi_aware()
        _aware["done"] = True


def window_at(x: int, y: int) -> int:
    """The top-level window under a screen point (0 when unknown)."""
    try:
        import ctypes
        from ctypes import wintypes

        u = ctypes.windll.user32
        u.WindowFromPoint.restype = wintypes.HWND
        u.GetAncestor.restype = wintypes.HWND
        hwnd = u.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        root = u.GetAncestor(hwnd, 2) if hwnd else 0   # GA_ROOT
        return int(root or hwnd or 0)
    except Exception:  # noqa: BLE001 - not knowing is reported, never guessed
        return 0


def click_screen(x: int, y: int, *, expect_window: int | str | None = None) -> dict:
    """A real click at a screen point. With `expect_window`, only when that window is
    what is under the point: a click meant for the browser, with the owner's chat or
    another app covering that spot, landed in the other window."""
    _ensure_dpi_aware()
    if expect_window not in (None, "", 0):
        under = window_at(x, y)
        if under != int(expect_window):
            return {"success": False, "x": int(x), "y": int(y),
                    "reason": "point_covered_by_other_window", "window_under_point": under}
    ok = mouse.click(int(x), int(y))
    return {"success": bool(ok), "x": int(x), "y": int(y)}


def right_click_screen(x: int, y: int) -> dict:
    _ensure_dpi_aware()
    return {"success": bool(mouse.right_click(int(x), int(y))), "x": int(x), "y": int(y)}


def double_click_screen(x: int, y: int) -> dict:
    _ensure_dpi_aware()
    return {"success": bool(mouse.double_click(int(x), int(y))), "x": int(x), "y": int(y)}


def scroll_screen(x: int, y: int, notches: int) -> dict:
    _ensure_dpi_aware()
    return {"success": bool(mouse.scroll(int(x), int(y), int(notches))),
            "x": int(x), "y": int(y), "notches": int(notches)}


def drag_screen(x0: int, y0: int, x1: int, y1: int) -> dict:
    _ensure_dpi_aware()
    return {"success": bool(mouse.drag(int(x0), int(y0), int(x1), int(y1))),
            "from": [int(x0), int(y0)], "to": [int(x1), int(y1)]}


def type_text(text: str) -> dict:
    n = keyboard.send_text(text or "")
    return {"success": n > 0, "chars": n}


def press(key: str) -> dict:
    return {"success": keyboard.press_key(key), "key": key}


def available() -> bool:
    return mouse.available() and keyboard.available()
