"""Desktop snapshot — the foreground window plus its operable controls.

Two read backends, tried in order:
1. **Win32 child controls** (`windows_uia.child_controls`) — robust for standard
   apps whose widgets are real HWND child windows.
2. **Real UIA accessibility tree** (`windows_uia_bridge.elements_for_window`, comtypes)
   — used as a FALLBACK when Win32 enumeration finds ~nothing, because custom-drawn
   apps (LINE / Electron / Qt / Chromium-based) paint their UI onto a single client
   HWND, so `EnumChildWindows` sees no chat rows / input box. Those apps DO expose a
   full UIA tree, so this turns their painted widgets into real, clickable elements
   with screen bounds — which `desktop_click` (center-of-bounds → real click) can act on.

Each operable control is tagged with a per-snapshot ref + revision (via the
ElementRegistry), mirroring the browser snapshot's ref discipline.
"""

from __future__ import annotations

from app.desktop.drivers import windows_uia as win
from app.desktop.element_registry import ElementRegistry
from app.logging_setup import get_logger

logger = get_logger("app.desktop.snapshot")

# Control classes that are typically not user-operable / noise.
_NOISE_CLASSES = {""}

# Win32 found this-few-or-fewer operable controls → the window is likely custom-drawn
# (its widgets aren't HWNDs); fall through to the UIA accessibility tree.
_WIN32_SPARSE = 2

# UIA roles worth surfacing/clicking in a desktop app snapshot (chat rows = listitem,
# message box = edit, send = button, etc.). Big container roles are dropped unless named.
_UIA_OPERABLE = {"button", "edit", "textbox", "combobox", "checkbox", "radio",
                 "listitem", "menuitem", "link", "hyperlink", "tab", "tabitem",
                 "treeitem", "splitbutton", "text"}
_UIA_CONTAINERS = {"window", "pane", "document", "group", "custom", "toolbar",
                   "statusbar", "titlebar", "menu", "menubar", "list", "tree", "table"}


def _valid_bounds(b) -> bool:
    return isinstance(b, (list, tuple)) and len(b) == 4 and b[2] > b[0] and b[3] > b[1]


def _map_uia_elements(res: dict, max_controls: int) -> list[dict] | None:
    """Turn a `windows_uia_bridge.elements_for_window` result into desktop-control
    dicts (class_name/text/enabled/visible/bounds). Keeps visible, on-screen, operable
    or named elements; drops unnamed big containers. Returns None if the full UIA tree
    isn't there (so the caller keeps the Win32 result). Pure → unit-testable."""
    if not res or not res.get("full_tree") or not res.get("elements"):
        return None
    out: list[dict] = []
    for e in res["elements"]:
        role = (e.get("role") or "").lower()
        name = (e.get("name") or e.get("text") or "").strip()
        bounds = e.get("bounds")
        if not e.get("visible", True) or not _valid_bounds(bounds):
            continue
        if role in _UIA_CONTAINERS:
            continue                       # window/pane/list shells are never click targets
        if not name and role not in _UIA_OPERABLE:
            continue                       # anonymous non-operable node → noise
        out.append({"class_name": role or "control", "text": name,
                    # What a field already holds: LINE's box held the message and 小言
                    # typed it again, so it would have gone out twice (2026-11-09).
                    "value": (str(e.get("value") or "") if role == "edit" else ""),
                    "enabled": bool(e.get("enabled", True)), "visible": True,
                    "focused": bool(e.get("focused", False)),
                    "keyboard_focusable": bool(e.get("keyboard_focusable", False)),
                    "bounds": list(bounds), "automation_id": e.get("automation_id", "")})
        if len(out) >= max_controls:
            break
    return out or None


def _uia_snapshot(handle: str, max_controls: int) -> list[dict] | None:
    """Read the window's real UIA accessibility tree (comtypes). None on any failure
    so the caller falls back to Win32 — never raises into the snapshot path."""
    try:
        from app.browser.windows_uia_bridge import (elements_for_window,
                                                     full_tree_available)
        if not full_tree_available():
            return None
        return _map_uia_elements(elements_for_window(handle), max_controls)
    except Exception as ex:  # noqa: BLE001 — COM/UIA can fail; degrade to Win32
        logger.info("desktop UIA snapshot unavailable (%s) → Win32", type(ex).__name__)
        return None


def read_operable_controls(handle: str, max_controls: int = 60) -> tuple[list[dict], str]:
    """Read controls without mutating the ref registry, for post-action verification."""
    controls = win.child_controls(handle, max_controls=max_controls)
    operable = [c for c in controls
                if c.get("visible") and c.get("class_name") not in _NOISE_CLASSES]
    source = "win32_child_controls"
    if len(operable) < _WIN32_SPARSE:
        uia = _uia_snapshot(handle, max_controls)
        if uia:
            operable, source = uia, "uia_tree"
    return operable, source


def build_window_snapshot(registry: ElementRegistry, max_controls: int = 60) -> dict:
    fg = win.get_foreground()
    if not fg:
        return {"success": False, "error_type": "no_foreground_window",
                "error_message": "目前沒有前景視窗"}
    handle = fg["window_handle"]
    operable, source = read_operable_controls(handle, max_controls=max_controls)
    revision, tagged = registry.store(handle, operable)
    # 只送模型『挑得到元素』需要的欄位:ref + 類型 + 名稱(截短)。座標(bounds)/visible 不送——
    # 點擊是用本機登記表(registry)裡的座標,模型用不到,送了只是白燒 token。
    box = fg.get("bounds") or {}

    def _shown(c: dict) -> dict:
        el = {"ref": c["ref"], "control_type": c["class_name"], "name": (c.get("text") or "")[:50],
              "enabled": c["enabled"]}
        if c.get("value"):
            el["value"] = str(c["value"])[:120]
        b = c.get("bounds") or []
        if box and len(b) == 4:
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if not (box.get("left", cx) <= cx < box.get("right", cx + 1)
                    and box.get("top", cy) <= cy < box.get("bottom", cy + 1)):
                # A list item scrolled out of sight: clicking it is refused, so say so
                # here - find it with the program's search box or scroll first.
                el["out_of_view"] = True
        return el

    elements = [_shown(c) for c in tagged]
    return {
        "success": True,
        "window": {"title": fg["title"], "process_name": fg["process_name"],
                   "window_handle": handle},
        "revision": revision,
        "elements": elements,
        "element_count": len(elements),
        "source": source,
    }
