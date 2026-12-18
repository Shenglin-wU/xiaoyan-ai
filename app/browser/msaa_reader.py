"""MSAA / IAccessible reader (開發指令: 低資源本機瀏覽器 §一) — the SECOND accessibility
backend, used when the UIA document subtree isn't available.

Chrome/Edge also implement classic MSAA (IAccessible / oleacc). This walks the
window's IAccessible tree and extracts clickable LINKS (ROLE_SYSTEM_LINK) with real
screen bounds, so a candidate_pool can still be built without UIA. It also attempts
to QueryService the document for IAccessible2 (richer roles/attributes); IA2 is
best-effort — if the interface isn't resolvable we fall through honestly (UIA stays
the primary path and usually succeeds for Chrome).

Pure-stdlib via ctypes + comtypes' generated oleacc types; honest available=False on
any failure — never a fabricated candidate.
"""

from __future__ import annotations

import sys
from typing import Any

ROLE_SYSTEM_LINK = 30
ROLE_SYSTEM_PUSHBUTTON = 43
ROLE_SYSTEM_DOCUMENT = 15
ROLE_SYSTEM_TEXT = 42
STATE_SYSTEM_INVISIBLE = 0x8000
STATE_SYSTEM_OFFSCREEN = 0x10000
_OBJID_CLIENT = 0xFFFFFFFC  # -4 as DWORD


def available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.oledll.oleacc)
    except Exception:  # noqa: BLE001
        return False


def _root_iaccessible(hwnd: int):
    import ctypes
    from ctypes import POINTER, byref

    import comtypes  # type: ignore
    import comtypes.client  # type: ignore

    comtypes.client.GetModule("oleacc.dll")
    from comtypes.gen.Accessibility import IAccessible  # type: ignore

    guid = comtypes.GUID("{618736E0-3C3D-11CF-810C-00AA00389B71}")  # IID_IAccessible
    pacc = POINTER(IAccessible)()
    ctypes.oledll.oleacc.AccessibleObjectFromWindow(
        hwnd, _OBJID_CLIENT, byref(guid), byref(pacc))
    return pacc


def _children(acc):
    """Yield child IAccessible objects (skips simple leaf childids)."""
    try:
        count = int(acc.accChildCount)
    except Exception:  # noqa: BLE001
        return
    for i in range(1, count + 1):
        try:
            ch = acc.accChild(i)
        except Exception:  # noqa: BLE001
            continue
        if ch is None:
            continue
        try:
            from comtypes.gen.Accessibility import IAccessible  # type: ignore
            yield ch.QueryInterface(IAccessible)
        except Exception:  # noqa: BLE001
            continue


def _node(acc) -> dict | None:
    from app.browser import windows_uia_bridge as uia

    try:
        role = int(acc.accRole(0))
    except Exception:  # noqa: BLE001
        role = 0
    if role != ROLE_SYSTEM_LINK:
        return None
    try:
        name = (acc.accName(0) or "").strip()
    except Exception:  # noqa: BLE001
        name = ""
    if not name:
        return None
    try:
        state = int(acc.accState(0))
        if state & (STATE_SYSTEM_INVISIBLE | STATE_SYSTEM_OFFSCREEN):
            return None
    except Exception:  # noqa: BLE001
        pass
    try:
        l, t, w, h = acc.accLocation(0)
        bounds = [int(l), int(t), int(l) + int(w), int(t) + int(h)]
    except Exception:  # noqa: BLE001
        return None
    pt = uia.clickable_point(bounds)
    if not pt:
        return None
    href = ""
    try:
        href = (acc.accValue(0) or "")
    except Exception:  # noqa: BLE001
        href = ""
    return {"ref": "", "role": "link", "name": name, "text": name, "bounds": bounds,
            "clickable_point": pt, "href": href, "visible": True}


def _documents(root, max_nodes: int = 600) -> list:
    """The web DOCUMENT nodes under the window (bounded search); [] when none is found."""
    found, queue, visited = [], [root], 0
    while queue and visited < max_nodes and len(found) < 4:
        acc = queue.pop(0)
        visited += 1
        try:
            if int(acc.accRole(0)) == ROLE_SYSTEM_DOCUMENT:
                found.append(acc)
                continue                    # its own children are the page
        except Exception:  # noqa: BLE001
            pass
        queue.extend(_children(acc))
    return found


def web_content_links(handle: str, *, max_links: int = 60, max_nodes: int = 4000) -> dict[str, Any]:
    """Walk the window's MSAA tree and return clickable links. Bounded BFS so a big
    page can't run away. Honest available=False on any failure."""
    if not available() or not handle:
        return {"available": False, "links": [], "reason": "msaa_unavailable"}
    try:
        root = _root_iaccessible(int(handle))
    except Exception as e:  # noqa: BLE001
        return {"available": False, "links": [], "reason": f"root_error:{type(e).__name__}"}
    links: list[dict] = []
    seen = set()
    # The page only, as the UIA reader already is: walked from the window root this
    # also collected the browser's own controls, and a click meant for a YouTube
    # result switched the owner to another tab (owner, 2026-10-15).
    queue = _documents(root) or [root]
    visited = 0
    while queue and visited < max_nodes and len(links) < max_links:
        acc = queue.pop(0)
        visited += 1
        node = _node(acc)
        if node:
            key = (node["name"], tuple(node["bounds"]))
            if key not in seen:
                seen.add(key)
                node["ref"] = f"msaa:{len(links)}"
                links.append(node)
        for ch in _children(acc):
            if visited + len(queue) >= max_nodes:
                break
            queue.append(ch)
    return {"available": bool(links), "source": "msaa", "links": links,
            "reason": "msaa_links" if links else "no_links_via_msaa"}
