"""Scope every vision capture/operation to the TARGET browser window only.

Self-isolation (the core fix): 小言 must never screenshot/click/type on its OWN
control surface (its chat/console). The old path screenshotted the whole primary
screen, so 小言's own UI entered the vision field of view and could be mis-clicked.

Here we (1) resolve the user's real, normal browser window, (2) REFUSE if the only
candidate is 小言's control surface (its tab is foreground) or there is no legitimate
browser, (3) focus that window and capture ONLY its rectangle. Vision then sees just
that window — 小言's own interface is not in view — so the model's free element choice
can never land on 小言's chat box. The capture geometry travels with the result so
screen_coordinate_mapper can map the vision-chosen point back to absolute coords.

No fixed coordinates, no platform selectors: only the FIELD OF VIEW is scoped; WHICH
element to click stays a live vision decision.
"""

from __future__ import annotations

from typing import Any


def is_control_surface(title: str, process: str = "") -> bool:
    """True if a window/tab is 小言's own control surface (must never be operated)."""
    from app.browser import tab_policy

    if tab_policy.classify_title(title or "") == tab_policy.CONTROL:
        return True
    blob = f"{title} {process}".lower()
    return any(m in blob for m in ("127.0.0.1:8800", "localhost:8800", "小言 ai", "小言ai"))


def resolve_target() -> dict[str, Any]:
    """The legitimate target browser window (handle/title), or a refusal reason.
    Refuses when there is no normal browser, or its foreground tab is 小言's own
    control surface."""
    from app.browser import runtime_router

    # The window 小言 is already working in comes first: picking 「the first browser
    # window」 here captured (and focused) a different Chrome window than the one the
    # actions went to, so vision clicks were mapped onto another window's layout.
    # (The calling task's own window, P0d W6 - never one another task works in.)
    win = runtime_router._window_we_work_in()
    if not win or not win.get("window_handle"):
        return {"ok": False, "reason": "no_target_browser"}
    title = win.get("window_title", "")
    if is_control_surface(title, win.get("browser", "")):
        return {"ok": False, "reason": "target_is_control_surface", "title": title}
    return {"ok": True, "handle": win["window_handle"], "title": title,
            "browser": win.get("browser", "")}


def capture_target_window(*, focus: bool = True) -> dict[str, Any]:
    """Resolve + guard + (focus) + capture ONLY the target browser window. Returns
    {ok, path, origin, size, image_size, handle, title} or {ok:False, reason}. Never
    captures the whole screen and never captures 小言's own control surface."""
    t = resolve_target()
    if not t.get("ok"):
        return t
    from app.browser import existing_browser_executor as uia
    from app.desktop import window_capture

    handle = t["handle"]
    if focus:
        try:
            uia.focus(handle)
        except Exception:  # noqa: BLE001
            pass
    cap = window_capture.capture_window(handle)
    if not cap.get("ok"):
        return {"ok": False, "reason": cap.get("reason", "capture_failed"), "handle": handle}
    return {**cap, "ok": True, "handle": handle, "title": t["title"]}
