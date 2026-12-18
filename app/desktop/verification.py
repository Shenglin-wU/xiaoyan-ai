"""Post-execution verification for desktop operations. Honest by construction."""

from __future__ import annotations

from app.desktop.drivers import windows_uia as win


def foreground_is(process_name: str | None = None, title_contains: str | None = None) -> list[str]:
    fg = win.get_foreground()
    if not fg:
        return []
    ev = []
    if process_name and process_name.lower() in (fg.get("process_name") or "").lower():
        ev.append("foreground_process_match")
    if title_contains and title_contains.lower() in (fg.get("title") or "").lower():
        ev.append("foreground_title_match")
    return ev


def control_text_contains(handle: str, expected: str) -> list[str]:
    text = win.read_control_text(handle)
    if text is None:
        return []
    if expected and expected in text:
        return ["control_text_contains"]
    if not expected:
        return ["control_text_read"]
    return []


def control_text_equals(handle: str, expected: str) -> list[str]:
    text = win.read_control_text(handle)
    if text is None:
        return []
    return ["control_text_equals"] if (text or "") == (expected or "") else []
