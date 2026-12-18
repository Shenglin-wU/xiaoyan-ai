"""Where is this window scrolled to?

Written because the first scroll tool reported 「已經到底了」 for a wheel that had
scrolled fifteen lines. The check compared the window's operable controls before
and after, and for a classic edit control none of that changes when the view
moves -- Notepad's Edit reports an empty name, an empty value and fixed bounds at
every scroll position. So a working scroll was indistinguishable from a dead one,
and the tool turned "I cannot see" into "there is nothing there", which is the
fall-through-as-a-finding mistake this codebase already has a name for.

Three signals, most general first, and an honest ``unknown`` when none of them can
answer. ``unknown`` must never be reported as 「at the end」.
"""

from __future__ import annotations

import ctypes
import sys
from typing import Any, Optional

EM_GETFIRSTVISIBLELINE = 0x00CE
_SCROLL_PATTERN_ID = 10004


def _uia_scroll_percent(handle: str) -> Optional[float]:
    """VerticalScrollPercent from the UIA ScrollPattern -- what modern apps expose."""
    try:
        from app.browser import windows_uia_bridge as uia

        if not uia.full_tree_available():
            return None
        from comtypes.gen.UIAutomationClient import (  # type: ignore
            IUIAutomationScrollPattern, TreeScope_Descendants)

        iuia = uia._uia()  # noqa: SLF001 - the one shared UIA factory
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return None
        for element in (root, *_scrollable_children(iuia, root, TreeScope_Descendants)):
            try:
                pattern = element.GetCurrentPattern(_SCROLL_PATTERN_ID)
                if not pattern:
                    continue
                scroll = pattern.QueryInterface(IUIAutomationScrollPattern)
                percent = float(scroll.CurrentVerticalScrollPercent)
            except Exception:  # noqa: BLE001
                continue
            # UIA reports -1 when the control cannot scroll at all.
            if percent >= 0:
                return percent
        return None
    except Exception:  # noqa: BLE001 - a probe must never break the action it measures
        return None


def _scrollable_children(iuia, root, scope, limit: int = 6) -> list:
    try:
        condition = iuia.CreateTrueCondition()
        found = root.FindAll(scope, condition)
        return [found.GetElement(i) for i in range(min(found.Length, limit))]
    except Exception:  # noqa: BLE001
        return []


def _first_visible_line(handle: str) -> Optional[int]:
    """Classic Edit controls answer directly which line is at the top."""
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.windll.user32
        lines: list[int] = []
        proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _visit(child, _param):
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(child, name, 64)
            if "edit" in (name.value or "").lower():
                lines.append(int(user32.SendMessageW(child, EM_GETFIRSTVISIBLELINE, 0, 0)))
            return True

        user32.EnumChildWindows(int(handle), proc(_visit), None)
        return lines[0] if lines else None
    except Exception:  # noqa: BLE001
        return None


def _control_fingerprint(controls: list[dict[str, Any]] | None) -> list:
    return [(str(c.get("name") or ""), str(c.get("value") or ""),
             tuple((c.get("bounds") or {}).get(k) for k in ("left", "top")))
            for c in (controls or [])]


def position(handle: str, controls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """A comparable position, and which signal produced it.

    ``source`` is part of the answer on purpose: a caller that only has the
    fingerprint signal knows its own blindness, and can say so instead of guessing.
    """
    percent = _uia_scroll_percent(handle)
    if percent is not None:
        return {"value": round(percent, 3), "source": "uia_scroll_percent", "reliable": True}
    line = _first_visible_line(handle)
    if line is not None:
        return {"value": line, "source": "first_visible_line", "reliable": True}
    return {"value": _control_fingerprint(controls), "source": "control_fingerprint",
            "reliable": False}


def compare(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Did the view move? ``moved`` is None when nothing could tell.

    None is not False. A caller that collapses the two says 「already at the end」
    about a window it simply could not read.
    """
    if before.get("source") != after.get("source"):
        return {"moved": None, "source": "changed_signal"}
    moved = before.get("value") != after.get("value")
    if not before.get("reliable") and not moved:
        # The weak signal cannot distinguish 「did not move」 from 「cannot see it move」.
        return {"moved": None, "source": before.get("source")}
    return {"moved": moved, "source": before.get("source")}
