"""Window / screen capture for visual understanding (開發指令 §八).

Captures the current screen (or a window region) so the page can be sent to a
Vision model, and reports the capture geometry the coordinate mapper needs. Uses
the existing desktop screenshot path (PowerShell System.Drawing) — no new deps.
"""

from __future__ import annotations

import sys
from typing import Any, Optional


def screen_size() -> tuple:
    if sys.platform != "win32":
        return (0, 0)
    try:
        import ctypes
        u = ctypes.windll.user32
        return (u.GetSystemMetrics(0), u.GetSystemMetrics(1))  # SM_CXSCREEN/SM_CYSCREEN
    except Exception:  # noqa: BLE001
        return (0, 0)


def capture_screen() -> dict[str, Any]:
    """Full primary-screen capture + geometry. Returns {ok, path, origin, size,
    image_size}. image_size is read lazily by the caller from the PNG if needed; we
    assume it equals the screen size (the screenshot is 1:1 physical pixels)."""
    try:
        from app.desktop import service as desktop

        r = desktop.execute("screenshot")
        if not r.get("success"):
            return {"ok": False, "reason": r.get("error_type", "screenshot_failed")}
        size = screen_size()
        return {"ok": True, "path": r.get("local_path"), "origin": (0, 0),
                "size": size, "image_size": size}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def window_region(handle: str) -> Optional[dict[str, Any]]:
    """Bounds of a window (for region-aware mapping). Returns {origin, size} or None."""
    try:
        from app.desktop.drivers import windows_uia as win
        info = win.window_info(int(handle))
        b = info.get("bounds") or {}
        if "left" in b:
            return {"origin": (b["left"], b["top"]), "size": (b["width"], b["height"])}
    except Exception:  # noqa: BLE001
        pass
    return None


def capture_window(handle: str) -> dict[str, Any]:
    """Capture ONLY a window's rectangle (not the whole screen) + its geometry, so the
    vision model sees just that window and the coordinate mapper can map points back to
    absolute screen coords. Returns {ok, path, origin, size, image_size} or
    {ok:False, reason}."""
    region = window_region(handle)
    if not region:
        return {"ok": False, "reason": "no_window_region"}
    ox, oy = region["origin"]
    w, h = region["size"]
    if not w or not h or w <= 0 or h <= 0:
        return {"ok": False, "reason": "bad_window_region"}
    try:
        from app.desktop import service as desktop

        r = desktop.execute("screenshot",
                            {"region": {"left": ox, "top": oy, "width": w, "height": h}})
        if not r.get("success"):
            return {"ok": False, "reason": r.get("error_type", "screenshot_failed")}
        return {"ok": True, "path": r.get("local_path"), "origin": (ox, oy),
                "size": (w, h), "image_size": (w, h)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}
