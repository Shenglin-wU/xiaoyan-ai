"""Windows UI Automation bridge (開發指令: 低資源本機瀏覽器 §一/§二).

Reads the user's NORMAL browser window via Windows UIA — no extension, no CDP, no
Chrome-for-Testing. Chrome/Edge expose their CHROME UI (tab strip, omnibox) to UIA
always, and WEB CONTENT (the page's links/buttons/inputs) once renderer
accessibility is on — and querying the tree via UIA is itself what makes Chrome
turn renderer accessibility ON. The full tree needs the COM backend (comtypes);
without it we return the limited Win32 child controls and signal the caller to use
the next backend (MSAA → keyboard → vision) — we never stop.

`web_content_links()` focuses on the Document (web-content) subtree and returns the
clickable result links with real screen bounds + a clickable centre point, so a
REAL candidate_pool can be built from the live page (not a mock).
"""

from __future__ import annotations

from app.runtime import input_gate  # every UIA action passes the owner-input gate

import re
import sys
from typing import Any, Optional

# Win32 control class -> a coarse role (Win32 fallback only).
_CLASS_ROLE = {"edit": "textbox", "button": "button", "combobox": "combobox"}

# UIA ControlType id -> coarse role. CORRECTED to the real UIA_ControlTypeIds — the
# previous map had wrong ids (50005 is Hyperlink/LINK, not edit; 50007 is ListItem;
# 50006 Image; 50013 RadioButton; 50018 Tab; 50019 TabItem), which is why result
# LINKS were never recognised and the candidate_pool came back empty.
_CONTROLTYPE_ROLE = {
    50000: "button", 50001: "calendar", 50002: "checkbox", 50003: "combobox",
    50004: "edit", 50005: "link", 50006: "image", 50007: "listitem",
    50008: "list", 50009: "menu", 50010: "menubar", 50011: "menuitem",
    50012: "progressbar", 50013: "radio", 50014: "scrollbar", 50015: "slider",
    50016: "spinner", 50017: "statusbar", 50018: "tab", 50019: "tabitem",
    50020: "text", 50021: "toolbar", 50022: "tooltip", 50023: "tree",
    50024: "treeitem", 50025: "custom", 50026: "group", 50027: "thumb",
    50028: "datagrid", 50029: "dataitem", 50030: "document", 50031: "splitbutton",
    50032: "window", 50033: "pane", 50034: "header", 50035: "headeritem",
    50036: "table", 50037: "titlebar", 50038: "separator",
}
_DOCUMENT_CT = 50030
_HYPERLINK_CT = 50005
_OPERABLE_ROLES = {"button", "textbox", "edit", "combobox", "checkbox", "radio",
                   "tab", "tabitem", "listitem", "option", "menuitem", "image", "link"}
_VALUE_PATTERN_ID = 10002          # UIA_ValuePatternId — Chrome exposes link URL here
_LEGACY_PATTERN_ID = 10018         # UIA_LegacyIAccessiblePatternId


def comtypes_available() -> bool:
    try:
        import comtypes  # type: ignore  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def full_tree_available() -> bool:
    """True when the full UIA accessibility tree (incl. page content) can be read."""
    return sys.platform == "win32" and comtypes_available()


def _b(bounds: dict | None):
    if not bounds or "left" not in bounds:
        return None
    return [bounds["left"], bounds["top"], bounds["right"], bounds["bottom"]]


def clickable_point(bounds) -> list | None:
    """Centre of a [l,t,r,b] rectangle (absolute screen px), or None if degenerate."""
    if not (isinstance(bounds, (list, tuple)) and len(bounds) == 4):
        return None
    l, t, r, b = bounds
    if r <= l or b <= t:
        return None
    return [int((l + r) / 2), int((t + b) / 2)]


def _visible_intersection(bounds, viewport_bounds) -> list | None:
    """Clip an element rectangle to the real top-level browser window."""
    if not (isinstance(bounds, (list, tuple)) and len(bounds) == 4
            and isinstance(viewport_bounds, (list, tuple)) and len(viewport_bounds) == 4):
        return None
    left = max(int(bounds[0]), int(viewport_bounds[0]))
    top = max(int(bounds[1]), int(viewport_bounds[1]))
    right = min(int(bounds[2]), int(viewport_bounds[2]))
    bottom = min(int(bounds[3]), int(viewport_bounds[3]))
    return [left, top, right, bottom] if right > left and bottom > top else None


def _element_bounds(element) -> list | None:
    try:
        rectangle = element.CurrentBoundingRectangle
        bounds = [int(rectangle.left), int(rectangle.top),
                  int(rectangle.right), int(rectangle.bottom)]
        return bounds if bounds[2] > bounds[0] and bounds[3] > bounds[1] else None
    except Exception:  # noqa: BLE001
        return None


def elements_for_window(handle: str) -> dict[str, Any]:
    """Operable elements of the browser window via UIA. With the COM backend it
    walks the accessibility tree; without it, Win32 child controls (limited) and
    flags `full_tree=False` so the caller uses the next backend."""
    if sys.platform != "win32" or not handle:
        return {"available": False, "full_tree": False, "elements": [],
                "reason": "non_windows_or_no_handle"}
    if full_tree_available():
        import time

        for attempt in range(2):           # a window mid-change refuses one read: ask again
            try:
                return _read_uia_tree(handle)
            except Exception as e:  # noqa: BLE001
                logger_warn(f"uia_tree_error:{type(e).__name__}:{str(e)[:160]}")
                if attempt == 0:
                    time.sleep(0.3)
    try:
        from app.desktop.drivers import windows_uia as win
        ctrls = win.child_controls(handle, max_controls=120)
        els = []
        for i, c in enumerate(ctrls):
            cls = (c.get("class_name") or "").lower()
            role = next((r for k, r in _CLASS_ROLE.items() if k in cls), "control")
            bounds = _b(c.get("bounds"))
            els.append({"ref": f"uia:{i}", "role": role, "name": c.get("text", ""),
                        "text": c.get("text", ""), "bounds": bounds,
                        "clickable_point": clickable_point(bounds),
                        "visible": c.get("visible", True), "enabled": c.get("enabled", True)})
        return {"available": bool(els), "full_tree": False, "elements": els,
                "reason": "win32_child_controls" if els else "page_not_exposed_to_uia"}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "full_tree": False, "elements": [],
                "reason": f"error:{type(e).__name__}"}


def page_elements_for_window(handle: str, *, max_elements: int = 400,
                             attempts: int = 3, settle_s: float = 0.4) -> dict[str, Any]:
    """Read only the active web-content Document subtree.

    Browser chrome controls (tabs, omnibox, menus) are not page controls and must
    never satisfy an in-page observation. Without the COM accessibility backend
    there is no honest way to separate those controls, so this reports unavailable
    and lets the perception hub continue to Vision.

    Chrome builds its accessibility tree lazily, on being asked. The first query
    returns an empty document while it is still being constructed - measured on a
    live window: 0 elements, then 106 on the next call with nothing happening in
    between. One empty read was being taken as 「UIA cannot see this page」 and the
    whole turn fell through to Vision, which is slower, less precise, and costs a
    model call per look. So an empty result is retried rather than believed.
    """
    if not full_tree_available() or not handle:
        return {"available": False, "full_tree": False, "elements": [],
                "reason": "page_document_backend_unavailable"}
    import time

    last: dict[str, Any] = {}
    for attempt in range(max(1, attempts)):
        try:
            last = _read_uia_document_tree(handle, max_elements=max_elements)
        except Exception as exc:  # noqa: BLE001
            logger_warn(f"uia_document_tree_error:{type(exc).__name__}:{str(exc)[:160]}")
            # A page being rebuilt (navigating, writing an answer) refuses one read the
            # way it returns one empty read: asked again, like the empty one.
            last = {"available": False, "full_tree": True, "elements": [],
                    "reason": f"error:{type(exc).__name__}"}
            if attempt + 1 < max(1, attempts):
                time.sleep(settle_s)
                continue
            return last
        if last.get("elements"):
            last["attempts"] = attempt + 1
            return last
        if attempt + 1 < max(1, attempts):
            time.sleep(settle_s)
    last["attempts"] = max(1, attempts)
    # Say which of the two happened: a page with nothing readable, or a tree that
    # never arrived. They lead to different next moves.
    # Overwrite, not setdefault: the reader reports success ("uia_document_tree")
    # even when it found nothing, and 「the tree read fine」 is the wrong thing to
    # tell a caller that got no page.
    last["reason"] = "page_document_empty"
    return last


def logger_warn(msg: str) -> None:  # tiny indirection so import stays light
    from app.logging_setup import get_logger

    get_logger("app.browser.windows_uia_bridge").warning(msg)


def _still_reading(where: str = "uia") -> None:
    """In an armed live session that has stopped (the owner stepped in), no UIA call starts and
    a read under way ends at its next part (app/runtime/input_gate.check_read). The normal app
    is never armed: nothing changes there."""
    from app.runtime import input_gate

    input_gate.check_read(where)


def _uia():
    import comtypes  # type: ignore
    import comtypes.client  # type: ignore

    _still_reading("uia")
    try:
        comtypes.CoInitialize()
    except Exception:  # noqa: BLE001 — already initialised on this thread
        pass
    try:
        return _create_uia()
    except ImportError as exc:
        # Another person's computer had read nothing through UIA since July: every
        # read ended in ModuleNotFoundError, so tabs, the address bar and the page were
        # never seen, a YouTube video that opened was 「not open」 and the play check
        # held the reply (2026-11-02). comtypes writes the UIA wrapper into a cache
        # once; a cache left by an interrupted write or another comtypes version
        # names modules that are not there. It is regenerated once from the DLL.
        logger_warn(f"uia_wrapper_cache_broken:{type(exc).__name__}:{str(exc)[:160]}")
        _forget_generated_wrappers()
        return _create_uia()


def _create_uia():
    import comtypes.client  # type: ignore

    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen.UIAutomationClient import (CUIAutomation,  # type: ignore
                                                 IUIAutomation)
    return comtypes.client.CreateObject(CUIAutomation, interface=IUIAutomation)


def _forget_generated_wrappers() -> None:
    """Remove comtypes' generated wrapper modules (a cache it rebuilds from the type
    libraries) from disk and from this process, keeping the package's own __init__."""
    import importlib
    import os

    try:
        from comtypes.client import _code_cache  # type: ignore

        gen_dir = _code_cache._find_gen_dir()
    except Exception:  # noqa: BLE001
        try:
            import comtypes.gen  # type: ignore

            gen_dir = list(comtypes.gen.__path__)[0]
        except Exception:  # noqa: BLE001
            return
    for name in list(sys.modules):
        if name.startswith("comtypes.gen."):
            sys.modules.pop(name, None)
    try:
        for entry in os.listdir(gen_dir):
            if entry.endswith(".py") and entry != "__init__.py":
                try:
                    os.remove(os.path.join(gen_dir, entry))
                except OSError:
                    pass
        cache = os.path.join(gen_dir, "__pycache__")
        if os.path.isdir(cache):
            for entry in os.listdir(cache):
                if not entry.startswith("__init__."):
                    try:
                        os.remove(os.path.join(cache, entry))
                    except OSError:
                        pass
    except OSError:
        pass
    importlib.invalidate_caches()


def _element_href(e) -> str:
    """Best-effort link URL via the Value pattern then LegacyIAccessible. Tolerates
    absence (we click by bounds, so href is only a ranking hint)."""
    for pid in (_VALUE_PATTERN_ID, _LEGACY_PATTERN_ID):
        try:
            pat = e.GetCurrentPattern(pid)
            if not pat:
                continue
            import comtypes  # type: ignore
            if pid == _VALUE_PATTERN_ID:
                from comtypes.gen.UIAutomationClient import IUIAutomationValuePattern  # type: ignore
                vp = pat.QueryInterface(IUIAutomationValuePattern)
                v = vp.CurrentValue
            else:
                from comtypes.gen.UIAutomationClient import (  # type: ignore
                    IUIAutomationLegacyIAccessiblePattern)
                lp = pat.QueryInterface(IUIAutomationLegacyIAccessiblePattern)
                v = lp.CurrentValue
            if v:
                return str(v)
        except Exception:  # noqa: BLE001
            continue
    return ""


def _owning_window(element) -> int:
    """The top-level HWND an element belongs to, 0 when it cannot be determined."""
    node = element
    # Deep editors sit far below the page's window: Gemini's prompt box is more than
    # 12 levels down, and at 12 its focus read 「window unknown」, so no question could
    # be typed there (2026-10-18). A page is never 80 deep.
    for _ in range(80):
        try:
            handle = int(node.CurrentNativeWindowHandle or 0)
        except Exception:  # noqa: BLE001
            handle = 0
        if handle:
            # The nearest handle in Chrome is its page child window
            # (Chrome_RenderWidgetHostHWND), never the browser window callers name:
            # every focused field read 「focus_outside_target」, so no typing into a page
            # was ever verified (measured on a Google Form, 2026-10-15).
            try:
                import ctypes

                root = int(ctypes.windll.user32.GetAncestor(handle, 2) or 0)   # GA_ROOT
            except Exception:  # noqa: BLE001 - not Windows: the handle as found
                root = 0
            return root or handle
        try:
            node = _uia().RawViewWalker.GetParentElement(node)
        except Exception:  # noqa: BLE001
            return 0
        if not node:
            return 0
    return 0


def focused_value(expected_window: str | int | None = None) -> dict[str, Any]:
    """Read the value of whatever currently has keyboard focus, in a named window.

    Typing reported success from 「n characters were sent」, which is not evidence
    that they landed anywhere. Chrome is not a standard edit control, so WM_GETTEXT
    cannot see it; UIA can, through the same Value pattern the link reader uses.

    expected_window matters more than it looks. Without it this reads whatever the
    SYSTEM has focused, so a probe whose keystrokes went to another window entirely
    still came back verified - the text had landed somewhere, and that was read as
    having landed in the field. Honest when it cannot look: available=False with a
    reason, never a guess."""
    if not comtypes_available():
        return {"available": False, "reason": "comtypes_missing", "value": ""}
    try:
        element = _uia().GetFocusedElement()
    except Exception as exc:  # noqa: BLE001 - COM/thread state must not break typing
        return {"available": False, "reason": f"uia_error:{type(exc).__name__}", "value": ""}
    if not element:
        return {"available": False, "reason": "no_focused_element", "value": ""}
    if expected_window:
        owner = _owning_window(element)
        if not owner:
            return {"available": False, "reason": "focus_window_unknown", "value": ""}
        if owner != int(expected_window):
            return {"available": False, "reason": "focus_outside_target", "value": ""}
    try:
        role = _CONTROLTYPE_ROLE.get(int(element.CurrentControlType), "")
    except Exception:  # noqa: BLE001
        role = ""
    try:
        name = str(element.CurrentName or "")
    except Exception:  # noqa: BLE001
        name = ""
    code_field = _asks_for_a_code(name, role or "edit") if role in _EDITABLE_ROLES else False
    return {"available": True, "reason": "", "value": "" if code_field else _element_href(element),
            "verification_code": code_field,
            "role": role, "editable": role in _EDITABLE_ROLES, "name": name,
            # Where it is: the same name is not the same field (two 「問題」 on one form).
            "bounds": _element_bounds(element),
            "password": _is_password(element)}


def set_focused_value(expected_window: str | int, text: str):
    """Put `text` into the editable field that has the keyboard focus in this window,
    through the Value pattern (no keys sent, the whole field replaced), and read it back.

    True when it reads back equal, False when the field took it otherwise, None when the
    focus is not in an editable field of this window (or it is a password field)."""
    if not comtypes_available():
        return None
    try:
        element = _uia().GetFocusedElement()
    except Exception:  # noqa: BLE001
        return None
    if not element or _owning_window(element) != int(expected_window):
        return None
    try:
        role = _CONTROLTYPE_ROLE.get(int(element.CurrentControlType), "")
        if role not in _EDITABLE_ROLES or bool(element.GetCurrentPropertyValue(30019)):  # IsPassword
            return None
        pattern = element.GetCurrentPattern(_VALUE_PATTERN_ID)
        if not pattern:
            return None
        from comtypes.gen.UIAutomationClient import IUIAutomationValuePattern  # type: ignore

        vp = pattern.QueryInterface(IUIAutomationValuePattern)
        if vp.CurrentIsReadOnly:
            return None
        input_gate.dispatch("uia_set_value", "windows_uia_bridge.py:387", lambda: vp.SetValue(text))
        import time as _time

        for _ in range(5):
            if (vp.CurrentValue or "") == text:
                return True
            _time.sleep(0.08)
        return False
    except Exception:  # noqa: BLE001 - COM may refuse; the caller says so
        return False


# What one read of a page asks of every element. Asked for one element at a time, each
# property is a call into the browser's process: a listing page of 1,900 elements took
# 2.8 s to read (measured 2026-11-12, and every page read of a long web job cost ~2.4 s).
# UIA can fetch them all with the search itself (a cache request), and can leave out what
# is not on screen before anything crosses over: the same page reads in 0.25 s, a page of
# 270 elements in 0.05 s instead of 0.4 s - the same elements, compared one by one.
_IS_OFFSCREEN_ID = 30022
_IS_PASSWORD_ID = 30019
_VALUE_VALUE_ID = 30045
_HAS_EXPAND_COLLAPSE_ID = 30028
_RUNTIME_ID = 30000
_CACHED_PROPERTIES = (30003, 30005, 30001, 30022, 30011, 30010, 30008, 30009,     # type, name, box, offscreen, id, enabled, focus, focusable
                      _IS_PASSWORD_ID, _VALUE_VALUE_ID, 30101, 30102, _HAS_EXPAND_COLLAPSE_ID,
                      _RUNTIME_ID)


def _runtime_id(e, cached: bool = False) -> str:
    """The element's UIA RuntimeId as text ("" when not given). The browser's own number
    for one accessibility node, kept while the node lives: measured in Chrome (2026-11-28)
    the same through re-reads, following a node that moves, and new for a node put in
    another's place. It is what says WHICH control a ref meant (app/browser/page_element)."""
    value = None
    if cached:
        try:
            value = e.GetCachedPropertyValue(_RUNTIME_ID)
        except Exception:  # noqa: BLE001 - not cached: asked below
            value = None
    if value is None or isinstance(value, (int, float, str)):
        try:
            value = e.GetRuntimeId()
        except Exception:  # noqa: BLE001
            return ""
    try:
        return ",".join(str(int(x)) for x in value)
    except (TypeError, ValueError):
        return ""


def _descendants(iuia, scope, *, on_screen: bool = False):
    """(the elements under `scope`, were their properties fetched with the search).
    `on_screen`: only those the browser says are on screen (callers that drop the rest
    anyway)."""
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants, TreeScope_Element  # type: ignore

    try:
        request = iuia.CreateCacheRequest()
        for property_id in _CACHED_PROPERTIES:
            request.AddProperty(property_id)
        request.TreeScope = TreeScope_Element
        wanted = iuia.CreatePropertyCondition(_IS_OFFSCREEN_ID, False) if on_screen else iuia.CreateTrueCondition()
        return scope.FindAllBuildCache(TreeScope_Descendants, wanted, request), True
    except Exception:  # noqa: BLE001 - a browser that refuses the cache is read as before
        return scope.FindAll(TreeScope_Descendants, iuia.CreateTrueCondition()), False


def _node(e, ref: str, *, cached: bool = False, gone: list | None = None) -> dict | None:
    """One element as a node, or None. An element that vanished while the tree was being
    read (a page still loading or writing an answer) is None too: its properties raise
    UIA_E_ELEMENTNOTAVAILABLE (0x80040201 - Windows words it 「事件無法啟動任何訂閱者」), and
    that one element used to abort the whole read - 44 window reads in the dev log during
    the ChatGPT / Claude page runs fell back to Win32 child controls (2026-11-09).
    `gone`: when given, a vanished element is counted in it (a read with one is not complete)."""
    try:
        return _node_of(e, ref, cached=cached)
    except Exception:  # noqa: BLE001 - gone: the rest of the page is still there
        if gone is not None:
            gone.append(ref)
        return None


def _node_of(e, ref: str, *, cached: bool = False) -> dict | None:
    kind = "Cached" if cached else "Current"

    def read(name: str, default=None):
        try:
            return getattr(e, kind + name)
        except Exception:  # noqa: BLE001
            return default

    ct = int(read("ControlType", 0) or 0)
    role = _CONTROLTYPE_ROLE.get(ct, "")
    name = (getattr(e, kind + "Name") or "")      # raises for an element that is gone: see _node
    if not role and not name:
        return None
    try:
        r = getattr(e, kind + "BoundingRectangle")
        bounds = [int(r.left), int(r.top), int(r.right), int(r.bottom)]
    except Exception:  # noqa: BLE001
        bounds = None
    offscreen = bool(read("IsOffscreen", False))
    node = {"ref": ref, "role": role or f"controltype:{ct}", "name": name, "text": name,
            "automation_id": (read("AutomationId", "") or ""), "bounds": bounds,
            "clickable_point": clickable_point(bounds), "visible": not offscreen,
            "enabled": bool(read("IsEnabled", True)),
            "focused": bool(read("HasKeyboardFocus", False)),
            "keyboard_focusable": bool(read("IsKeyboardFocusable", False)),
            "runtime_id": _runtime_id(e, cached)}
    if role in ("edit", "combobox"):
        # What a field holds tells a filled field from an empty one (「未命名的問題」 vs a
        # new blank question); passwords are never read.
        # ... and neither is what stands in a field that asks for an account verification
        # code: the owner may be typing it there this very second (2026-12-08).
        if _asks_for_a_code(name, role):
            node["value"] = ""
            node["verification_code"] = True
        else:
            node["value"] = _cached_field_value(e) if cached else _field_value(e)
        # A password field is marked so nothing types into it (app/safety/credential_guard).
        if _is_password(e, cached):
            node["password"] = True
        if (_cached_suggests(e, ct) if cached else _suggests(e)):
            # A type-ahead (「類別」, 「城市」): text alone does not fill it, a choice does.
            node["suggests"] = True
    elif role == "listitem" and name:
        # A choice a type-ahead or a list box is offering: named as one, so the snapshot
        # can show it (an offered 「房地產經紀人」 was page content nobody was told about).
        try:
            aria_role = e.GetCachedPropertyValue(_ARIA_ROLE_ID) if cached else e.GetCurrentPropertyValue(_ARIA_ROLE_ID)
            if str(aria_role or "").lower() == "option":
                node["role"] = "option"
        except Exception:  # noqa: BLE001
            pass
    elif role == "text" and name:
        # A page heading (<h1>…, role="heading") reaches UIA as a TEXT element whose ARIA
        # role says heading: no control type is 「heading」, so no element of a real page read
        # ever carried that role, and the profile-page account check - which needs the page's
        # main heading - could never pass in the owner's browser (fill-only live run,
        # 2026-12-05; its offline tests had fed it role "heading" directly).
        try:
            aria_role = e.GetCachedPropertyValue(_ARIA_ROLE_ID) if cached else e.GetCurrentPropertyValue(_ARIA_ROLE_ID)
            if str(aria_role or "").lower() == "heading":
                node["role"] = "heading"
                level = _heading_level(e, cached)
                if level:
                    node["heading_level"] = level
        except Exception:  # noqa: BLE001
            pass
    elif role == "list" and name:
        # What a named list shows now (「問題類型」 → 簡答): without it the model set every
        # question's type again, a whole round each. (A page has few of these: asked live.)
        node["value"] = _list_choice(e)
    elif role in ("checkbox", "radio"):
        # Ticked or not: who sees a post and where else it goes are often one of these, and
        # their state is part of what a publish authorization covers (P0c T6). None = the
        # browser did not say. (A page has few of these: asked live.)
        node["checked"] = _toggle_state(e)
    return node


_IS_TOGGLE_AVAILABLE_ID = 30041        # UIA_IsTogglePatternAvailablePropertyId
_TOGGLE_STATE_ID = 30086               # UIA_ToggleToggleStatePropertyId (0 off, 1 on, 2 indeterminate)
_IS_SELECTION_ITEM_AVAILABLE_ID = 30036  # UIA_IsSelectionItemPatternAvailablePropertyId


def _toggle_state(e) -> bool | None:
    """True / False for a checkbox or radio button that says so itself; None when it does
    not (no pattern, an indeterminate box, an element that is gone). NOT verified on a real
    browser in the round that added it (2026-12-01, offline only): a state that cannot be
    read makes a publish on that page stop, it never passes."""
    try:
        if bool(e.GetCurrentPropertyValue(_IS_TOGGLE_AVAILABLE_ID)):
            state = int(e.GetCurrentPropertyValue(_TOGGLE_STATE_ID))
            return True if state == 1 else False if state == 0 else None
        if bool(e.GetCurrentPropertyValue(_IS_SELECTION_ITEM_AVAILABLE_ID)):
            return bool(e.GetCurrentPropertyValue(_IS_SELECTED_PROPERTY))
    except Exception:  # noqa: BLE001 - not readable is an answer of its own
        return None
    return None


def _cached_text(e, property_id: int) -> str:
    try:
        value = e.GetCachedPropertyValue(property_id)
    except Exception:  # noqa: BLE001
        return ""
    return value if isinstance(value, str) else ""


def _is_password(e, cached: bool = False) -> bool:
    try:
        return bool(e.CachedIsPassword if cached else e.GetCurrentPropertyValue(_IS_PASSWORD_ID))
    except Exception:  # noqa: BLE001 - not knowable here; the typing paths ask again
        return False


def _asks_for_a_code(name: str, role: str = "edit") -> bool:
    try:
        from app.browser import account_challenge

        return account_challenge.is_code_field(str(name or ""), str(role or "edit"))
    except Exception:  # noqa: BLE001 - not knowable: read nothing
        return True


# What a field holds is read up to this many characters. 80 cut every real post short, so a
# filled composer could never be read back whole (2026-12-13); it covers Facebook's longest
# post (63,206). Passwords and code fields are never read at all.
FIELD_VALUE_MAX = 64000


def _cached_field_value(e) -> str:
    try:
        if bool(e.CachedIsPassword):
            return ""
    except Exception:  # noqa: BLE001 - not knowing whether it is a password: nothing is read
        return ""
    return _cached_text(e, _VALUE_VALUE_ID).strip()[:FIELD_VALUE_MAX]


_HEADING_LEVEL_ID = 30173            # UIA_HeadingLevelPropertyId: HeadingLevel1..9 = 80051..80059
_ARIA_LEVEL_RE = re.compile(r"(?:^|;)\s*level\s*=\s*(\d+)", re.I)


def _heading_level(e, cached: bool = False) -> int:
    """A heading's level (1 = the page's main heading), 0 when the browser does not say. Asked
    as UIA's own HeadingLevel, else read from the ARIA properties 「level=N」 - both are what
    the browser reports for the element, never guessed from size or position."""
    try:
        value = int(e.GetCurrentPropertyValue(_HEADING_LEVEL_ID) or 0)
        if 80051 <= value <= 80059:
            return value - 80050
    except Exception:  # noqa: BLE001
        pass
    try:
        props = e.GetCachedPropertyValue(_ARIA_PROPERTIES_ID) if cached else e.GetCurrentPropertyValue(_ARIA_PROPERTIES_ID)
        m = _ARIA_LEVEL_RE.search(str(props or ""))
        return int(m.group(1)) if m and 1 <= int(m.group(1)) <= 9 else 0
    except Exception:  # noqa: BLE001
        return 0


def _cached_suggests(e, control_type: int) -> bool:
    try:
        expandable = bool(e.GetCachedPropertyValue(_HAS_EXPAND_COLLAPSE_ID))
    except Exception:  # noqa: BLE001
        expandable = False
    return suggests_from(control_type, _cached_text(e, _ARIA_PROPERTIES_ID).lower(), expandable)


def _list_choice(e) -> str:
    try:
        pat = e.GetCurrentPattern(_SELECTION_PATTERN_ID)
        if not pat:
            return ""
        from comtypes.gen.UIAutomationClient import IUIAutomationSelectionPattern  # type: ignore

        chosen = pat.QueryInterface(IUIAutomationSelectionPattern).GetCurrentSelection()
        return str(chosen.GetElement(0).CurrentName or "").strip()[:40] if chosen.Length else ""
    except Exception:  # noqa: BLE001
        return ""


def _field_value(e) -> str:
    try:
        if bool(getattr(e, "CurrentIsPassword", False)):
            return ""
        pattern = e.GetCurrentPattern(_VALUE_PATTERN_ID)
        if not pattern:
            return ""
        from comtypes.gen.UIAutomationClient import IUIAutomationValuePattern  # type: ignore

        return (pattern.QueryInterface(IUIAutomationValuePattern).CurrentValue or "").strip()[:FIELD_VALUE_MAX]
    except Exception:  # noqa: BLE001
        return ""


def _read_uia_tree(handle: str, *, max_elements: int = 250) -> dict[str, Any]:
    """Walk the browser window's UIA accessibility tree (comtypes). Returns operable
    elements with correct role/name/automation_id/bounds/clickable_point."""
    import comtypes  # type: ignore
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

    iuia = _uia()
    root = iuia.ElementFromHandle(int(handle))
    if not root:
        return {"available": False, "full_tree": True, "elements": [], "reason": "no_root"}
    found = root.FindAll(TreeScope_Descendants, iuia.CreateTrueCondition())
    els = []
    n = min(found.Length, max_elements)
    for i in range(n):
        node = _node(found.GetElement(i), f"uia:{i}")
        if node:
            els.append(node)
    return {"available": bool(els), "full_tree": True, "elements": els,
            "reason": "uia_tree", "total": found.Length}


def _page_documents(iuia, root) -> list:
    """Every Document element under the browser window, in tree order."""
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

    found = root.FindAll(TreeScope_Descendants, iuia.CreatePropertyCondition(30003, _DOCUMENT_CT))
    return [found.GetElement(i) for i in range(found.Length)]


def _read_uia_document_tree(handle: str, *, max_elements: int = 400) -> dict[str, Any]:
    """Return visible nodes from the current page Document subtree only - and say whether
    that is ALL of them.

    `complete` is True only when the read did not stop at `max_elements`, every page
    document was read (or lies inside one that was), and no element vanished while it was
    being read. A read that stopped at the cap said nothing about it: a second 「刪除」 past
    the 400th control was never counted and the first was called unique (UIA completeness
    audit, 2026-11-28). `on_screen_only`: only what the browser says is on screen is read;
    uniqueness on the whole page is asked of page_census, never of this read.

    Chrome lists an iframe's document twice - inside the page's document AND as a Document
    of its own (measured 2026-11-28: 8 documents for a page with 6 iframes, the first
    holding every one of them). Reading them all counted each iframe control twice; a
    document already read inside another is skipped, and elements are kept once by their
    RuntimeId."""
    iuia = _uia()
    root = iuia.ElementFromHandle(int(handle))
    if not root:
        return {"available": False, "full_tree": True, "complete": False, "elements": [],
                "reason": "no_root"}
    documents = _page_documents(iuia, root)
    if not documents:
        return {"available": False, "full_tree": True, "complete": False, "elements": [],
                "reason": "no_document_subtree"}

    window_bounds = _element_bounds(root)
    if not window_bounds:
        return {"available": False, "full_tree": True, "complete": False, "elements": [],
                "reason": "window_bounds_unavailable"}

    elements: list[dict] = []
    seen: set[str] = set()
    gone: list = []
    scanned = 0
    read_docs = covered = failed = 0
    stopped_at_cap = False
    for document_index, document in enumerate(documents):
        if stopped_at_cap:
            break
        doc_id = _runtime_id(document)
        if doc_id and doc_id in seen:
            covered += 1                      # read already, inside the page's document
            continue
        _still_reading("page_document")
        try:
            found, cached = _descendants(iuia, document, on_screen=True)
            count = found.Length
        except Exception:  # noqa: BLE001 - one unreadable document makes the read incomplete
            failed += 1
            continue
        # A FindAll cannot be cut part way; what it returned after a stop is not used.
        _still_reading("page_document_read")
        read_docs += 1
        if doc_id:
            seen.add(doc_id)
        for element_index in range(count):
            if element_index % _READ_CHECK_EVERY == 0:
                _still_reading("page_elements")
            scanned += 1
            node = _node(found.GetElement(element_index),
                         f"page:{document_index}:{element_index}", cached=cached, gone=gone)
            if not node:
                continue
            rid = node.get("runtime_id") or ""
            if rid:
                if rid in seen:
                    continue
                seen.add(rid)
            if not node.get("visible", True):
                continue
            bounds = node.get("bounds")
            if bounds:
                visible_bounds = _visible_intersection(bounds, window_bounds)
                if not visible_bounds:
                    continue
                node["visible_bounds"] = visible_bounds
                node["clickable_point"] = clickable_point(visible_bounds)
            else:
                node["clickable_point"] = None
            node["scope"] = "web_content"
            if len(elements) >= max_elements:
                stopped_at_cap = True         # one more was there: the read is not all of it
                break
            elements.append(node)
    complete = not stopped_at_cap and not failed and not gone and (read_docs + covered) == len(documents)
    _still_reading("page_read_done")
    return {
        "available": bool(elements),
        "full_tree": True,
        "complete": complete,
        "stopped_at_cap": stopped_at_cap,
        "on_screen_only": True,
        "documents_total": len(documents),
        "documents_read": read_docs,
        "documents_inside_another": covered,
        "documents_unreadable": failed,
        "elements_vanished": len(gone),
        "elements": elements,
        "reason": "uia_document_tree" if elements else "no_visible_document_elements",
        "document_count": len(documents),
        "total_scanned": scanned,
        "window_bounds": window_bounds,
    }


# How often a long element loop asks whether the session has stopped (a cheap flag read).
_READ_CHECK_EVERY = 25

_CENSUS_PROPERTIES = (30003, 30005, 30001, 30022, 30011, _RUNTIME_ID)    # type, name, box, offscreen, id, runtime id


def _census_rows(iuia, scope, condition=None):
    """(rows, nothing vanished) for every element under `scope` matching `condition` (all
    of them when None), on screen or not: {element, runtime_id, role, name, automation_id,
    bounds, offscreen}."""
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants, TreeScope_Element  # type: ignore

    wanted = condition if condition is not None else iuia.CreateTrueCondition()
    try:
        request = iuia.CreateCacheRequest()
        for property_id in _CENSUS_PROPERTIES:
            request.AddProperty(property_id)
        request.TreeScope = TreeScope_Element
        found, cached = scope.FindAllBuildCache(TreeScope_Descendants, wanted, request), True
    except Exception:  # noqa: BLE001 - a browser that refuses the cache is read live
        found, cached = scope.FindAll(TreeScope_Descendants, wanted), False
    _still_reading("census_read")
    kind = "Cached" if cached else "Current"
    rows, whole = [], True
    for i in range(found.Length):
        if i % _READ_CHECK_EVERY == 0:
            _still_reading("census_elements")
        e = found.GetElement(i)
        try:
            ct = int(getattr(e, kind + "ControlType") or 0)
            name = str(getattr(e, kind + "Name") or "")
            try:
                r = getattr(e, kind + "BoundingRectangle")
                bounds = [int(r.left), int(r.top), int(r.right), int(r.bottom)]
            except Exception:  # noqa: BLE001
                bounds = None
            rows.append({"element": e, "runtime_id": _runtime_id(e, cached),
                         "role": _CONTROLTYPE_ROLE.get(ct, f"controltype:{ct}"),
                         "name": " ".join(name.split()),
                         "automation_id": str(getattr(e, kind + "AutomationId") or "").strip(),
                         "bounds": bounds, "offscreen": bool(getattr(e, kind + "IsOffscreen"))})
        except Exception:  # noqa: BLE001 - vanished while read: the census is not whole
            whole = False
    return rows, whole


def _whole_page_rows(iuia, root, condition=None) -> tuple[list[dict], bool]:
    """Every matching element of every page document, on screen or not, each once (by
    RuntimeId). Whole = nothing failed or vanished and every element had an id."""
    rows: list[dict] = []
    seen: set[str] = set()
    whole = True
    for document in _page_documents(iuia, root):
        _still_reading("census_document")
        doc_id = _runtime_id(document)
        if doc_id and doc_id in seen:
            continue
        if doc_id:
            seen.add(doc_id)
        try:
            found, ok = _census_rows(iuia, document, condition)
            if condition is not None:
                # A condition search does not return the nested documents themselves, so
                # they are marked read by a search of their own.
                for nested in _census_rows(iuia, document,
                                           iuia.CreatePropertyCondition(30003, _DOCUMENT_CT))[0]:
                    if nested["runtime_id"]:
                        seen.add(nested["runtime_id"])
        except Exception:  # noqa: BLE001
            whole = False
            continue
        whole = whole and ok
        for row in found:
            rid = row["runtime_id"]
            if not rid:
                whole = False             # cannot be told from a copy of itself
            elif rid in seen:
                continue
            else:
                seen.add(rid)
            rows.append(row)
    return rows, whole


def page_census(handle: str, *, name: str | None = None) -> dict[str, Any]:
    """Every control of the page - no cap, on screen or not, every document, each counted
    once - as {runtime_id, role, name, automation_id, bounds, offscreen}. `name`: only the
    controls of that name (spaces aside). `complete` False: the count cannot be trusted (an
    element vanished or could not be told apart), so uniqueness is not established by it."""
    if not full_tree_available() or not handle:
        return {"available": False, "complete": False, "controls": [],
                "reason": "page_document_backend_unavailable"}
    try:
        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"available": False, "complete": False, "controls": [], "reason": "no_root"}
        rows, whole = _whole_page_rows(iuia, root)
        wanted = " ".join(str(name).split()) if name is not None else None
        controls = [{k: v for k, v in row.items() if k != "element"} for row in rows
                    if wanted is None or row["name"] == wanted]
        return {"available": True, "complete": whole, "controls": controls,
                "elements_counted": len(rows)}
    except Exception as exc:  # noqa: BLE001 - not counted is not 「one」
        logger_warn(f"uia_census_error:{type(exc).__name__}")
        return {"available": False, "complete": False, "controls": [],
                "reason": f"error:{type(exc).__name__}"}


def page_headings(handle: str) -> dict[str, Any]:
    """Every heading of the page - on screen or not, every document, no cap - as {name, level,
    offscreen}: the census (`_whole_page_rows`) asked for the elements whose ARIA role is
    heading, each with the level the browser reports (`_heading_level`, 0 = not said).
    `complete` False: an element vanished or could not be told apart, so how many there are
    is not known. The page read the snapshot uses sees only what is on screen: on the live
    account check (2026-12-05) it found 6 headings one time and 1 the next on the same page."""
    if not full_tree_available() or not handle:
        return {"available": False, "complete": False, "headings": [], "reason": "page_document_backend_unavailable"}
    try:
        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"available": False, "complete": False, "headings": [], "reason": "no_root"}
        rows, whole = _whole_page_rows(iuia, root, iuia.CreatePropertyCondition(_ARIA_ROLE_ID, "heading"))
        headings = []
        for row in rows:
            try:
                level = _heading_level(row["element"])
            except Exception:  # noqa: BLE001 - vanished while read
                whole, level = False, 0
            headings.append({"name": row["name"], "level": level, "offscreen": row["offscreen"]})
        return {"available": True, "complete": whole, "headings": headings}
    except Exception as exc:  # noqa: BLE001 - not read is not 「none」
        logger_warn(f"uia_headings_error:{type(exc).__name__}")
        return {"available": False, "complete": False, "headings": [], "reason": f"error:{type(exc).__name__}"}


def _locate(iuia, root, *, name: str, role: str, bounds=None, automation_id: str = "",
            runtime_id: str = "", moved_ok: bool = False) -> dict[str, Any]:
    """Find THE control a read described, in the whole page as it is now.

    With its RuntimeId: the one element with that id, of the same kind, name and
    AutomationId (wherever it is now). Without one: the same kind, name and AutomationId at
    the same place (a few pixels), exactly one; an unnamed control must still be unnamed.
    `moved_ok` (a control pressed again after the page moved it): the ONE control of that
    kind and name on the whole page - never for an unnamed control.
    Returns {ok, element, row} or {ok: False, error, count}."""
    control_type = _ROLE_CONTROLTYPE.get(str(role or "").lower())
    if control_type is None:
        return {"ok": False, "error": "target_not_describable"}
    wanted_name = " ".join(str(name or "").split())
    condition = iuia.CreatePropertyCondition(30003, control_type)
    if automation_id:
        condition = iuia.CreateAndCondition(condition, iuia.CreatePropertyCondition(30011, str(automation_id)))
    rows, whole = _whole_page_rows(iuia, root, condition)
    same = [r for r in rows if r["name"] == wanted_name and r["automation_id"] == str(automation_id or "")]
    if runtime_id:
        hits = [r for r in same if r["runtime_id"] == runtime_id]
        if len(hits) == 1:
            return {"ok": True, "element": hits[0]["element"], "row": hits[0]}
        if any(r["runtime_id"] == runtime_id for r in rows):
            # The same node, now named differently: not what was read.
            return {"ok": False, "error": "page_element_changed", "count": 0}
        if not moved_ok:
            return {"ok": False, "error": "page_element_not_found", "count": 0}
    if moved_ok:
        if not wanted_name:
            return {"ok": False, "error": "page_element_not_identifiable", "count": len(same)}
        if not whole:
            return {"ok": False, "error": "page_count_incomplete", "count": len(same)}
        if len(same) == 1:
            return {"ok": True, "element": same[0]["element"], "row": same[0]}
        return {"ok": False, "count": len(same),
                "error": "page_element_not_found" if not same else "ambiguous_page_element"}
    if not (isinstance(bounds, (list, tuple)) and len(bounds) == 4):
        return {"ok": False, "error": "target_not_describable"}
    at = [r for r in same if r["bounds"] and all(abs(int(a) - int(b)) <= 4 for a, b in zip(r["bounds"], bounds))]
    if len(at) == 1:
        return {"ok": True, "element": at[0]["element"], "row": at[0]}
    return {"ok": False, "count": len(at),
            "error": "page_element_not_found" if not at else "ambiguous_page_element"}


def locate_page_element(handle: str, target: dict, *, moved_ok: bool = False) -> dict[str, Any]:
    """`_locate` for a target from a page read ({role, name|label, bounds, automation_id,
    runtime_id}); answers what the control is now, never the live element itself."""
    from app.browser import page_element

    if not full_tree_available() or not handle:
        return {"ok": False, "error": "invoke_backend_unavailable"}
    try:
        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"ok": False, "error": "no_root"}
        found = _locate(iuia, root, name=page_element.name_of(target), role=page_element.role_of(target),
                        bounds=target.get("bounds"), automation_id=page_element.automation_id_of(target),
                        runtime_id=page_element.runtime_id_of(target), moved_ok=moved_ok)
        if found.get("ok"):
            return {"ok": True, **{k: v for k, v in found["row"].items() if k != "element"}}
        return found
    except Exception as exc:  # noqa: BLE001 - not found is the honest answer to an error
        logger_warn(f"uia_locate_error:{type(exc).__name__}")
        return {"ok": False, "error": f"error:{type(exc).__name__}"}


_EDITABLE_ROLES = {"edit", "textbox", "searchbox", "combobox"}


def _descriptor_match_score(node: dict, descriptor: dict) -> int:
    """How well a live editable node is the field a read described; -1 = not it.

    Never by place alone: a field of another name at the same spot scored 9 on kind and
    place and took the text (UIA identity fix, 2026-11-28). The read's RuntimeId decides
    when both sides have one; otherwise the AutomationId and the name must agree (an
    unnamed field must still be unnamed), and the place only tells same-named fields apart -
    an unnamed field with no AutomationId is only it AT its place."""
    from app.browser import page_element

    if (node.get("role") or "").lower() not in _EDITABLE_ROLES:
        return -1
    wanted_role = (descriptor.get("role") or "").lower()
    if wanted_role and wanted_role not in _EDITABLE_ROLES:
        return -1
    want = page_element.identity(descriptor)
    have = page_element.identity(node)
    if want.runtime_id and have.runtime_id:
        return 100 if (want.runtime_id == have.runtime_id
                       and want.automation_id == have.automation_id and want.name == have.name) else -1
    if want.automation_id != have.automation_id or want.name != have.name:
        return -1
    score = 10
    if wanted_role and node.get("role") == wanted_role:
        score += 4
    at_place = False
    if want.bounds and have.bounds:
        if list(want.bounds) == list(have.bounds):
            score += 5
            at_place = True
        elif page_element.near(want.bounds, have.bounds, 8):
            score += 3
            at_place = True
    if not want.name and not want.automation_id and not at_place:
        return -1
    return score


_TAB_ITEM_CT = 50019
_BUTTON_CT = 50000
_INVOKE_PATTERN_ID = 10000
_SELECTION_ITEM_PATTERN_ID = 10010


_ROLE_CONTROLTYPE = {role: ct for ct, role in _CONTROLTYPE_ROLE.items()}
_ROLE_CONTROLTYPE["option"] = 50007          # a list item that is a choice (aria role option)


def invoke_page_element(handle: str, *, name: str, role: str, bounds,
                        moved_ok: bool = False, automation_id: str = "",
                        runtime_id: str = "") -> dict[str, Any]:
    """Press ONE control of the web page through UIA Invoke - the page's own button,
    not a mouse event at a point.

    Measured on YouTube Studio: a mouse click on 「上傳影片」 hovered it (the tooltip
    showed) and opened nothing; Invoke on the same button opened the upload dialog.

    Searched ONLY inside the page's Document subtrees, never the whole window: a
    window-wide search for 「關閉」 found 15 controls and the first was Chrome's own
    window close button - the owner's window with 13 tabs closed.

    The control is found again in the WHOLE page as it is now (every document, on screen or
    not) and must be the one the read described (`_locate`): by its RuntimeId when the read
    had one, else by kind, name, AutomationId and place - exactly one. Found nowhere is
    `page_element_not_found`, more than one `ambiguous_page_element`: nothing is pressed.

    `moved_ok`: the same control pressed again inside one browser_steps call, after the
    page moved it (a Google Form's 「新增問題」 follows the question just added). Then
    the ONE control of that name and kind in the page is it; two or none is refused.

    A confirmed control with no Invoke answers `not_invokable` with where it is NOW
    (`bounds`, `point`): a caller may click there, never at the read's old point."""
    if not full_tree_available() or not handle:
        return {"success": False, "error": "invoke_backend_unavailable"}
    if _ROLE_CONTROLTYPE.get(str(role or "").lower()) is None:
        return {"success": False, "error": "target_not_describable"}
    if not runtime_id and not moved_ok and not (isinstance(bounds, (list, tuple)) and len(bounds) == 4):
        return {"success": False, "error": "target_not_describable"}
    try:
        from comtypes.gen.UIAutomationClient import IUIAutomationInvokePattern  # type: ignore

        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"success": False, "error": "no_root"}
        found: dict = {}
        # A moved control may be mid-redraw (a Google Form's toolbar after a question type
        # changes): looked for again a few times, never more than one taken.
        for attempt in range(4 if moved_ok else 1):
            if attempt:
                import time

                time.sleep(0.4)
            found = _locate(iuia, root, name=name, role=role, bounds=bounds,
                            automation_id=automation_id, runtime_id=runtime_id, moved_ok=moved_ok)
            if found.get("ok") or found.get("error") == "ambiguous_page_element":
                break
        if not found.get("ok"):
            if moved_ok:
                logger_warn(f"relocate_refused:{role}:{found.get('error')}:count={found.get('count')}")
            return {"success": False, "error": found.get("error") or "page_element_not_found",
                    "count": found.get("count", 0)}
        element, row = found["element"], found["row"]
        # Not pressed when something covers it, a dialog it is not in is open, or it is not
        # known to be on screen and enabled - and nothing else is tried in its place.
        check = interaction_check(iuia, element, handle, name)
        if not check.get("ok"):
            return {"success": False, "error": "target_not_available", "reason": check.get("reason"),
                    "on_top": check.get("on_top"), "by": check.get("by")}
        pattern = element.GetCurrentPattern(_INVOKE_PATTERN_ID)
        if not pattern:
            live = row.get("bounds")
            return {"success": False, "error": "not_invokable", "bounds": live,
                    "point": clickable_point(live), "runtime_id": row.get("runtime_id", "")}
        input_gate.dispatch("uia_invoke", "windows_uia_bridge.py:992", lambda: pattern.QueryInterface(IUIAutomationInvokePattern).Invoke())
        return {"success": True, "invoked": True, "runtime_id": row.get("runtime_id", "")}
    except Exception as exc:  # noqa: BLE001
        logger_warn(f"uia_invoke_error:{type(exc).__name__}")
        return {"success": False, "error": f"error:{type(exc).__name__}"}


def press_boxless_page_element(handle: str, *, name: str, role: str,
                               automation_id: str = "", runtime_id: str = "") -> dict[str, Any]:
    """Press a page control that reports no rectangle of its own (an option laid out
    through its children): THE control the read described - by its RuntimeId, else the ONE
    named control of that kind on the whole page - pressed through accessibility, else
    clicked on the first part of it that has a place, only where that part is what lies
    under the point. Two of that name, or none, is refused.

    Such a control was read, named and offered to the model, and every click on it
    answered 「no usable click point」 (Facebook's page form, 2026-11-10)."""
    if not full_tree_available() or not handle or not (name or runtime_id):
        return {"success": False, "error": "invoke_backend_unavailable"}
    if _ROLE_CONTROLTYPE.get(str(role or "").lower()) is None:
        return {"success": False, "error": "target_not_describable"}
    try:
        from comtypes.gen.UIAutomationClient import IUIAutomationInvokePattern  # type: ignore

        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"success": False, "error": "no_root"}
        found = _locate(iuia, root, name=name, role=role, automation_id=automation_id,
                        runtime_id=runtime_id, moved_ok=not runtime_id)
        if not found.get("ok"):
            return {"success": False, "count": found.get("count", 0),
                    "error": found.get("error") or "page_element_not_found"}
        element = found["element"]
        # No box of its own: judged on the first part that has one; none known is a refusal.
        part = element if _element_bounds(element) else _first_part_with_box(iuia, element)
        check = interaction_check(iuia, part, handle, "") if part is not None else {
            "ok": False, "reason": "visibility_uncertain"}
        if not check.get("ok"):
            return {"success": False, "error": "target_not_available", "reason": check.get("reason")}
        pattern = element.GetCurrentPattern(_INVOKE_PATTERN_ID)
        if pattern:
            input_gate.dispatch("uia_invoke", "windows_uia_bridge.py:1028", lambda: pattern.QueryInterface(IUIAutomationInvokePattern).Invoke())
            return {"success": True, "how": "invoke"}
        if _click_option(iuia, element, handle):
            return {"success": True, "how": "mouse"}
        return {"success": False, "error": "not_invokable"}
    except Exception as exc:  # noqa: BLE001
        logger_warn(f"uia_boxless_press_error:{type(exc).__name__}")
        return {"success": False, "error": f"error:{type(exc).__name__}"}


_IS_SELECTED_PROPERTY = 30079        # UIA_SelectionItemIsSelectedPropertyId


def tab_items_for_window(handle: str) -> dict[str, Any]:
    """The window's TabItems, found by type rather than by walking the first 250
    elements: the tree lists the page before the browser's own strip, so behind a page
    with a few hundred elements (the owner's 20-tab window read 489) every tab fell past
    the cap and the strip read as 「only the active tab」 - closing or reusing a tab
    failed with tabs_unreadable."""
    if not full_tree_available() or not handle:
        return {"available": False, "full_tree": False, "elements": []}
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

    iuia = _uia()
    root = iuia.ElementFromHandle(int(handle))
    if not root:
        return {"available": False, "full_tree": True, "elements": []}
    found = root.FindAll(TreeScope_Descendants, iuia.CreatePropertyCondition(30003, _TAB_ITEM_CT))
    in_page = _page_tab_ids(iuia, root)
    els = []
    left_out = 0
    for i in range(found.Length):
        element = found.GetElement(i)
        if in_page and tab_identity(element) in in_page:
            left_out += 1                 # a tab bar drawn by the page, not a browser tab
            continue
        node = _node(element, f"uia-tab:{i}")
        if not node:
            continue
        # Which tab is in front is asked of the tab itself (SelectionItem.IsSelected).
        # It was guessed by comparing the tab's name with the window's title - and the
        # browser adds its own notes to a tab's name (「- 音訊播放中」, 「- 高記憶體用量 -
        # 917 MB」) that the window title does not carry, so a playing tab in front read
        # as 「not selected」 (live, 2026-11-11).
        try:
            node["selected"] = bool(element.GetCurrentPropertyValue(_IS_SELECTED_PROPERTY))
        except Exception:  # noqa: BLE001 - not offered: the title comparison still applies
            pass
        node["tab_id"] = tab_identity(element)
        els.append(node)
    return {"available": bool(els), "full_tree": True, "elements": els,
            "page_tabs_left_out": left_out, "page_tabs_known": in_page is not None}


def _page_tab_ids(iuia, root) -> Optional[set]:
    """Identities of the TabItems that lie INSIDE a page document: a tab bar the web page
    draws itself (role="tab" - a Facebook profile's 貼文 / 關於 / 朋友 / 相片…), which UIA
    reports with the same control type as the browser's own tabs. Counted as browser tabs,
    the work window of the fill-only live run (2026-12-05) held 「9 tabs, 1 ours」 after it
    reached the account's profile page, and the page's own selected tab made the work tab
    read as changed. None when the page documents cannot be read: every TabItem then still
    counts (the cautious side - an unknown tab is not taken as ours)."""
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

    try:
        ids: set = set()
        cond = iuia.CreatePropertyCondition(30003, _TAB_ITEM_CT)
        for doc in _page_documents(iuia, root):
            inner = doc.FindAll(TreeScope_Descendants, cond)
            for i in range(inner.Length):
                tab_id = tab_identity(inner.GetElement(i))
                if tab_id:
                    ids.add(tab_id)
        return ids
    except Exception:  # noqa: BLE001
        return None


def tab_identity(element) -> str:
    """The tab's own identity for as long as it is open (UIA RuntimeId). Measured in
    Chrome (2026-11-15): the same through a page change and a new title (「Song A」 →
    「Song B」) and while another tab is selected. A title is not: YouTube's next song
    renamed the tab 小言 had to close, and it was 「not found」 (installed log, 11-15)."""
    try:
        return ",".join(str(int(x)) for x in element.GetRuntimeId())
    except Exception:  # noqa: BLE001 - no identity: the title is all there is
        return ""


def select_tab_item(handle: str, tab_id: str) -> dict[str, Any]:
    """Bring the tab with this identity to the front of its window by its own
    SelectionItem - no mouse, so nothing else is clicked. Checked by the tab saying it
    is selected afterwards."""
    if not full_tree_available() or not handle or not tab_id:
        return {"success": False, "error": "tab_backend_unavailable"}
    try:
        from comtypes.gen.UIAutomationClient import (  # type: ignore
            IUIAutomationSelectionItemPattern, TreeScope_Descendants)
        import time as _time

        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"success": False, "error": "no_root"}
        tabs = root.FindAll(TreeScope_Descendants, iuia.CreatePropertyCondition(30003, _TAB_ITEM_CT))
        tab = next((tabs.GetElement(i) for i in range(tabs.Length)
                    if tab_identity(tabs.GetElement(i)) == tab_id), None)
        if tab is None:
            return {"success": False, "error": "tab_not_found"}
        sel = tab.GetCurrentPattern(_SELECTION_ITEM_PATTERN_ID)
        if not sel:
            return {"success": False, "error": "tab_not_selectable"}
        item = sel.QueryInterface(IUIAutomationSelectionItemPattern)
        input_gate.dispatch("uia_select", "windows_uia_bridge.py:1111", lambda: item.Select())
        for _ in range(8):
            _time.sleep(0.15)
            try:
                if bool(item.CurrentIsSelected):
                    return {"success": True}
            except Exception:  # noqa: BLE001
                break
        return {"success": False, "error": "not_selected"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": f"select_tab_error:{type(exc).__name__}"}


def close_tab_item(handle: str, title: str, *, band_bottom: int | None = None,
                   first_of_same: bool = False, tab_id: str = "") -> dict[str, Any]:
    """Press the close button of the ONE tab whose name is exactly `title`.

    Chrome ignores Ctrl+W sent with SendInput on this machine, and pressing it on
    whatever is in front could close the wrong page. The tab's own close button is
    found under its TabItem and invoked. More than one tab with that exact name is
    refused (which one is not known) unless `first_of_same` - the owner asked for
    all of them to go, so which goes first does not matter. `band_bottom` keeps a
    page's own tab widgets (below the browser's strip) out of it."""
    if not full_tree_available() or not handle:
        return {"success": False, "error": "tab_backend_unavailable"}
    try:
        from comtypes.gen.UIAutomationClient import (  # type: ignore
            IUIAutomationInvokePattern, TreeScope_Descendants)

        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"success": False, "error": "no_root"}
        tabs = root.FindAll(TreeScope_Descendants, iuia.CreatePropertyCondition(30003, _TAB_ITEM_CT))
        matches = []
        for i in range(tabs.Length):
            tab = tabs.GetElement(i)
            if tab_id:
                # The tab itself, whatever it is called now.
                if tab_identity(tab) == tab_id:
                    matches.append(tab)
                continue
            if (tab.CurrentName or "") != title:
                continue
            if band_bottom is not None:
                try:
                    if int(tab.CurrentBoundingRectangle.top) > band_bottom:
                        continue
                except Exception:  # noqa: BLE001
                    pass
            matches.append(tab)
        if not matches:
            return {"success": False, "error": "tab_not_found"}
        if len(matches) > 1 and not first_of_same:
            return {"success": False, "error": "ambiguous_tab", "count": len(matches)}
        buttons = matches[0].FindAll(TreeScope_Descendants,
                                     iuia.CreatePropertyCondition(30003, _BUTTON_CT))
        if not buttons.Length:
            # With many tabs open Chrome shows the close button only on the ACTIVE
            # tab: in the owner's 14-tab window two probe tabs could not be closed.
            # Select the tab (its own SelectionItem), then its close button exists.
            try:
                from comtypes.gen.UIAutomationClient import IUIAutomationSelectionItemPattern  # type: ignore
                import time as _time

                sel = matches[0].GetCurrentPattern(_SELECTION_ITEM_PATTERN_ID)
                if sel:
                    input_gate.dispatch("uia_select", "windows_uia_bridge.py:1178", lambda: sel.QueryInterface(IUIAutomationSelectionItemPattern).Select())
                    for _ in range(6):
                        _time.sleep(0.25)
                        buttons = matches[0].FindAll(
                            TreeScope_Descendants, iuia.CreatePropertyCondition(30003, _BUTTON_CT))
                        if buttons.Length:
                            break
            except Exception:  # noqa: BLE001 - fall through to the honest refusal
                pass
        if not buttons.Length:
            return {"success": False, "error": "close_button_not_found"}
        pattern = buttons.GetElement(buttons.Length - 1).GetCurrentPattern(_INVOKE_PATTERN_ID)
        if not pattern:
            return {"success": False, "error": "close_button_not_invokable"}
        input_gate.dispatch("uia_invoke", "windows_uia_bridge.py:1192", lambda: pattern.QueryInterface(IUIAutomationInvokePattern).Invoke())
        return {"success": True, "invoked": True}
    except Exception as exc:  # noqa: BLE001
        logger_warn(f"uia_close_tab_error:{type(exc).__name__}")
        return {"success": False, "error": f"error:{type(exc).__name__}"}


_ARIA_PROPERTIES_ID = 30102        # UIA_AriaPropertiesPropertyId: 「expanded=false;haspopup=listbox;…」


def _aria(element) -> str:
    try:
        return str(element.GetCurrentPropertyValue(_ARIA_PROPERTIES_ID) or "").lower()
    except Exception:  # noqa: BLE001
        return ""


def suggests_from(control_type: int, aria: str, expandable: bool) -> bool:
    """Is this editable field a type-ahead - one that offers choices for what is typed and
    wants one of them chosen (a category, a city, a tag, a search box)?

    Read on Facebook's 「建立粉絲專頁」 (2026-11-10): 「類別」 is a ComboBox with the Value and
    ExpandCollapse patterns and 「haspopup=listbox」; the plain fields beside it are Edits
    with Value only."""
    aria = str(aria or "").lower()
    popup = re.search(r"haspopup=(\w+)", aria)
    if popup and popup.group(1) not in ("false", "none", "dialog"):
        return True
    complete = re.search(r"autocomplete=(\w+)", aria)
    if complete and complete.group(1) not in ("none", "false", "inline"):
        return True
    return int(control_type or 0) == 50003 and bool(expandable)      # ComboBox that opens


def _suggests(element) -> bool:
    try:
        expandable = bool(element.GetCurrentPattern(10005))           # ExpandCollapse
        return suggests_from(int(element.CurrentControlType), _aria(element), expandable)
    except Exception:  # noqa: BLE001 - not knowing: an ordinary field
        return False


def _focus_within(iuia, element) -> bool:
    """Is the keyboard focus on this element or inside it? A Google Form's question box
    puts the caret on an inner editable layer, so 「the same element」 alone refused a
    field the cursor really was in."""
    try:
        focused = iuia.GetFocusedElement()
        walker = iuia.ControlViewWalker
        node = focused
        for _ in range(6):
            if node is None:
                return False
            if iuia.CompareElements(node, element):
                return True
            node = walker.GetParentElement(node)
    except Exception:  # noqa: BLE001 - not knowing is not 「in the field」
        return False
    return False


def _is_at(iuia, element, x: int, y: int) -> bool:
    """Is `element` (or something inside it) what lies at that screen point?"""
    try:
        from comtypes.gen.UIAutomationClient import tagPOINT  # type: ignore

        node = iuia.ElementFromPoint(tagPOINT(int(x), int(y)))
        walker = iuia.ControlViewWalker
        for _ in range(8):
            if node is None:
                return False
            if iuia.CompareElements(node, element):
                return True
            node = walker.GetParentElement(node)
    except Exception:  # noqa: BLE001 - not knowing is not 「it is there」
        return False
    return False


def _same_box(a, b, slack: int = 3) -> bool:
    try:
        return all(abs(int(x) - int(y)) <= slack for x, y in zip(a, b)) and len(a) == len(b) == 4
    except (TypeError, ValueError):
        return False


def _plain_name(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def top_verdict(target_bounds, target_name: str, chain: list[dict]) -> dict[str, Any]:
    """Is the control read from the page what lies on top at its point? `chain`: the
    element UIA hit-tests at that point, then its parents ({name, bounds}). Pure.

    Clear when the chain reaches the control itself (the point is on it or on something
    inside it). Anything else on top - a popup with no role and no buttons, a picture or a
    canvas with words drawn in it, an invisible layer - covers it: UIA can still READ and
    even press a covered control (that is how a post went out through a popup, M9-D), so
    being on the page says nothing about being reachable.

    Who the control IS (2026-12-08, second acceptance round): when the chain says, node by
    node, whether it is the control itself (`is_target`, from UIA's own element identity),
    only that counts - a box proves nothing. The round's 「西瓜」 lay under an 「廣告」 layer
    spread over its list: the layer (and the box around the list) is the list's size, one
    pixel larger than the option, so 「a nameless node of the same box」 read as the option
    and the covered option was pressed. Without identity a box counts only with the
    control's own name; a nameless node of the same box is never taken for it, and a control
    with neither identity nor name cannot be confirmed (unknown, a refusal)."""
    if not chain:
        return {"state": "unknown", "reason": "nothing_at_point"}
    if any("is_target" in node for node in chain):
        if any(node.get("is_target") for node in chain):
            return {"state": "clear"}
    elif not str(target_name or "").strip():
        return {"state": "unknown", "reason": "no_identity_to_confirm"}
    else:
        for node in chain:
            if _same_box(node.get("bounds"), target_bounds) and node.get("name") \
                    and _plain_name(node.get("name")) == _plain_name(target_name):
                return {"state": "clear"}
    # What covers it: the nearest thing with a name, else the element at the point itself.
    named = next((n for n in chain if str(n.get("name") or "").strip()), None)
    by = named or chain[0]
    return {"state": "covered", "by": {"name": str(by.get("name") or "")[:80], "bounds": by.get("bounds"),
                                       "role": str(by.get("role") or "")}, "point_bounds": chain[0].get("bounds")}


def _points_in(bounds) -> list[tuple[int, int]]:
    left, top, right, bottom = (int(v) for v in bounds)
    w, h = right - left, bottom - top
    return [(left + w // 2, top + h // 2), (left + w // 4, top + h // 2), (left + 3 * w // 4, top + h // 2),
            (left + w // 2, top + h // 4), (left + w // 2, top + 3 * h // 4)]


# How many times a point is asked before its answer counts (see `what_is_on_top`).
HIT_TEST_ASKS = 6
HIT_TEST_GAP_S = 0.25


def _runtime_id_of(node) -> str:
    try:
        return ",".join(str(int(x)) for x in node.GetRuntimeId())
    except Exception:  # noqa: BLE001
        return ""


def settled_answer(answers: list) -> int | None:
    """Pure: the index of the hit-test answer to use, or None. The FIRST answer at a point is
    never used - Chrome may give a cached approximation there (the deepest control whose box
    holds the point, blind to what lies over it) - and an answer counts only when the next
    one, asked later, is the same: two answers in a row after the first. Two equal answers
    that include the first are not two independent looks."""
    for i in range(2, len(answers)):
        if answers[i] and answers[i] == answers[i - 1]:
            return i
    return None


def what_is_on_top(handle: str | int, bounds, name: str = "", *, element=None,
                   runtime_id: str = "") -> dict[str, Any]:
    """Hit-test a page control read from window `handle`: {state: clear | covered | unknown,
    by?, point?, reason?}. Looks at the control's middle (and four inner points when another
    WINDOW - not the page - lies over the middle: 小言's own ball or chat, a notification).
    Reading only: nothing is clicked or moved.

    `element` (the control itself) or its `runtime_id`: then 「clear」 means the control is IN
    the chain at the point - by UIA's own identity, never by a box that looks the same."""
    try:
        if not bounds or len(bounds) != 4 or int(bounds[2]) - int(bounds[0]) < 2 or int(bounds[3]) - int(bounds[1]) < 2:
            return {"state": "unknown", "reason": "no_bounds"}
        from comtypes.gen.UIAutomationClient import tagPOINT  # type: ignore
        from app.desktop import input_controller

        iuia = _uia()
        walker = iuia.ControlViewWalker
        target_id = str(runtime_id or "") or (_runtime_id_of(element) if element is not None else "")
        another_window = 0
        for x, y in _points_in(bounds):
            under = input_controller.window_at(x, y)
            if under and int(under) != int(handle):
                another_window = int(under)
                continue                       # another program's window there: try another point
            # Chrome answers a UIA hit-test from a cache: the first question at a point gets
            # an APPROXIMATE answer (the deepest control whose box holds the point, blind to
            # what is drawn over it) or the previous point's answer, and starts the exact
            # hit-test in the page; the exact answer is there a moment later. Measured on the
            # mock site (2026-11-17): a text box under a notice read 「clear」 on the first
            # question, a button read as covered by the control checked before it. So the
            # first answer is thrown away and two later answers in a row must agree
            # (`settled_answer`); none settling is 「not known」, a refusal.
            import time as _time

            nodes, keys = [], []
            for attempt in range(HIT_TEST_ASKS):
                if attempt:
                    _time.sleep(HIT_TEST_GAP_S)
                node = iuia.ElementFromPoint(tagPOINT(int(x), int(y)))
                nodes.append(node)
                keys.append((_runtime_id_of(node),) + _node_key(node) if node is not None else ())
                if settled_answer(keys) is not None:
                    break
            at = settled_answer(keys)
            if at is None:
                return {"state": "unknown", "reason": "hit_test_unsettled", "point": [x, y]}
            node = nodes[at]
            chain = []
            for _ in range(12):
                if node is None:
                    break
                try:
                    r = node.CurrentBoundingRectangle
                    link = {"name": str(node.CurrentName or ""), "role": _role_of(node),
                            "bounds": [int(r.left), int(r.top), int(r.right), int(r.bottom)]}
                    try:
                        # The kind in the bridge's own words: `role` above is Windows' localized
                        # name of it (「按鈕」「文件」 on a Chinese Windows - first real look, 2026-12-09).
                        link["kind"] = _CONTROLTYPE_ROLE.get(int(node.CurrentControlType), "")
                    except Exception:  # noqa: BLE001 - the localized name stays
                        pass
                    if target_id:
                        link["is_target"] = _runtime_id_of(node) == target_id
                    chain.append(link)
                except Exception:  # noqa: BLE001 - an element gone mid-walk ends the chain
                    break
                node = walker.GetParentElement(node)
            # `path`: the kinds and boxes from the element at the point upwards - no names (a
            # read-only look keeps where a control sits in the page, never what the page says).
            path = [{"role": str(n.get("kind") or n.get("role") or ""), "bounds": n.get("bounds"),
                     **({"is_target": bool(n["is_target"])} if "is_target" in n else {})} for n in chain]
            return {**top_verdict(bounds, name, chain), "point": [x, y],
                    "identity": "runtime_id" if target_id else "box_and_name", "path": path}
        return {"state": "unknown", "reason": "other_window_on_top", "window": another_window}
    except Exception as exc:  # noqa: BLE001 - not knowing is reported as such, never as clear
        return {"state": "unknown", "reason": f"error:{type(exc).__name__}"}


# ---- whether a page control may be acted on now (2026-11-30, G6 of the live GUI evaluation) --
# UIA Invoke presses a control whatever lies on top of it: a 儲存 under a modal dialog and
# under a notice banner was pressed three times and saved three times. Every press, write,
# focus and click of a page control - by UIA or by the mouse - is decided here first.
_IS_DIALOG_ID = 30174               # UIA_IsDialogPropertyId (role=dialog / alertdialog)

# Tests replace the live check (`INTERACTION["check"]`); None is the real one.
INTERACTION: dict = {"check": None}


def _within(iuia, element, container) -> bool:
    """Is `element` the container or inside it?"""
    try:
        walker = iuia.RawViewWalker
        node = element
        for _ in range(80):
            if node is None:
                return False
            if iuia.CompareElements(node, container):
                return True
            node = walker.GetParentElement(node)
    except Exception:  # noqa: BLE001 - not knowing is not 「inside」
        return False
    return False


def _blocking_dialog(iuia, element, dialogs: list):
    """The open dialog that keeps the control from being acted on, or None.

    A dialog the control is not inside blocks it - unless that dialog is itself inside a
    dialog the control IS inside: the composer's own header (501x61, measured 2026-12-13 on a
    real Facebook Page) sits inside the composer that holds the field, and blocked every fill.
    Not knowing whether it is nested (`_within` False on any error) keeps it a blocker; the
    hit test after this still refuses anything that lies over the control."""
    holding = [d for d in dialogs if _within(iuia, element, d)]
    for d in dialogs:
        if any(d is h for h in holding):
            continue
        if any(_within(iuia, d, h) for h in holding):
            continue
        return d
    return None


def _open_dialogs(iuia, root) -> list:
    """Dialogs shown in the page now (on screen, with a box). Raises when it cannot ask."""
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

    cond = iuia.CreatePropertyCondition(_IS_DIALOG_ID, True)
    out = []
    for doc in _page_documents(iuia, root):
        found = doc.FindAll(TreeScope_Descendants, cond)
        for i in range(found.Length):
            d = found.GetElement(i)
            try:
                if bool(d.CurrentIsOffscreen):
                    continue
                b = _element_bounds(d)
            except Exception:  # noqa: BLE001 - one gone mid-look is not shown
                continue
            if b and b[2] - b[0] >= 4 and b[3] - b[1] >= 4:
                out.append(d)
    return out


def dialog_membership(handle) -> dict[str, Any]:
    """Reading only. Every dialog shown in the page with the RuntimeIds of the controls INSIDE
    it - its descendants in the accessibility tree, not what merely lies under its box (the
    first real fill, 2026-12-09: controls of the page behind an open composer were counted as
    the composer's). {available, dialogs: [{runtime_id, bounds, members, inside}]} - `inside`:
    the dialogs this one is itself inside (a header nested in a composer)."""
    if not full_tree_available() or not handle:
        return {"available": False, "reason": "page_document_backend_unavailable"}
    try:
        from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"available": False, "reason": "no_root"}
        rows = []
        for d in _open_dialogs(iuia, root):
            rid = _runtime_id_of(d)
            if not rid:
                return {"available": False, "reason": "dialog_without_identity"}
            found = d.FindAll(TreeScope_Descendants, iuia.CreateTrueCondition())
            members = []
            for i in range(found.Length):
                m = _runtime_id_of(found.GetElement(i))
                if m:
                    members.append(m)
            rows.append({"runtime_id": rid, "bounds": _element_bounds(d), "members": members})
        held = {r["runtime_id"]: set(r["members"]) for r in rows}
        for r in rows:
            r["inside"] = [o for o, mem in held.items() if o != r["runtime_id"] and r["runtime_id"] in mem]
        return {"available": True, "dialogs": rows}
    except Exception as exc:  # noqa: BLE001 - not read is said, never guessed
        logger_warn(f"uia_dialog_membership_error:{type(exc).__name__}")
        return {"available": False, "reason": f"error:{type(exc).__name__}"}


def why_not_actable(handle, target: dict) -> dict[str, Any]:
    """Reading only: asks about a control from a page read the SAME question a press or a fill
    is held to (`interaction_check`), and says which open dialogs it is in. Nothing is focused,
    written or pressed. {found, ok, reason, on_top_state, dialogs_open, dialogs: [{size,
    contains_it, inside_one_that_contains_it, is_the_blocker, name}], ancestors: [{kind, size,
    is_dialog}]} - `is_the_blocker`: the dialog the dialog rule of `interaction_check_live`
    names (`_blocking_dialog`: the first open dialog the control is not inside and that is not
    nested inside one it is inside); `ancestors`: the control's parents
    in the accessibility tree, nearest first, up to the page's document. Each dialog's `name`
    is handed to the caller, which keeps only what kind of title it is."""
    from app.browser import page_element

    if not full_tree_available() or not handle:
        return {"found": False, "error": "page_document_backend_unavailable"}
    try:
        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"found": False, "error": "no_root"}
        hit = _locate(iuia, root, name=page_element.name_of(target), role=page_element.role_of(target),
                      bounds=target.get("bounds"), automation_id=page_element.automation_id_of(target),
                      runtime_id=page_element.runtime_id_of(target))
        if not hit.get("ok"):
            return {"found": False, "error": str(hit.get("error") or "page_element_not_found")}
        element = hit["element"]
        check = interaction_check(iuia, element, handle, page_element.name_of(target))
        dialogs = _open_dialogs(iuia, root)
        holding = [d for d in dialogs if _within(iuia, element, d)]
        named = _blocking_dialog(iuia, element, dialogs)   # the rule interaction_check_live uses
        rows = []
        for d in dialogs:
            b = _element_bounds(d)
            contains = any(d is h for h in holding)
            blocker = named is not None and d is named
            try:
                title = str(d.CurrentName or "")[:80]
            except Exception:  # noqa: BLE001
                title = ""
            rows.append({"size": [b[2] - b[0], b[3] - b[1]] if b else None, "contains_it": contains,
                         "inside_one_that_contains_it": (not contains) and any(_within(iuia, d, h) for h in holding),
                         "is_the_blocker": blocker, "name": title})
        top = check.get("on_top") if isinstance(check.get("on_top"), dict) else {}
        return {"found": True, "ok": bool(check.get("ok")), "reason": str(check.get("reason") or ""),
                "on_top_state": str(top.get("state") or ""), "on_top_reason": str(top.get("reason") or ""),
                "dialogs_open": len(dialogs), "dialogs": rows, "ancestors": _ancestor_chain(iuia, element, root)}
    except Exception as exc:  # noqa: BLE001 - not known is said
        logger_warn(f"uia_why_not_actable_error:{type(exc).__name__}")
        return {"found": False, "error": f"error:{type(exc).__name__}"}


def _ancestor_chain(iuia, element, root, limit: int = 40) -> list[dict[str, Any]]:
    """Reading only: the control's parents, nearest first, up to and including the page's
    document (or the window's root). Kinds, sizes and whether each is a dialog - no names."""
    out: list[dict[str, Any]] = []
    try:
        walker = iuia.RawViewWalker
        node = walker.GetParentElement(element)
        for _ in range(limit):
            if node is None:
                break
            try:
                kind = _CONTROLTYPE_ROLE.get(int(node.CurrentControlType), "other")
            except Exception:  # noqa: BLE001
                kind = "unknown"
            try:
                is_dialog = bool(node.GetCurrentPropertyValue(_IS_DIALOG_ID))
            except Exception:  # noqa: BLE001
                is_dialog = False
            b = _element_bounds(node)
            out.append({"kind": kind, "size": [b[2] - b[0], b[3] - b[1]] if b else None, "is_dialog": is_dialog})
            if kind == "document" or iuia.CompareElements(node, root):
                break
            node = walker.GetParentElement(node)
    except Exception as exc:  # noqa: BLE001 - what was read is kept, the rest is said
        out.append({"kind": f"error:{type(exc).__name__}", "size": None, "is_dialog": False})
    return out


_MISSING = object()


def interaction_verdict(*, enabled, offscreen, bounds, blocking_dialog: str | None, on_top: dict,
                        bounds_after=_MISSING) -> dict:
    """Pure: may the control be acted on? Anything not known to be fine is a refusal.

    `bounds_after`: the control's box read again AFTER the hit test (which takes half a
    second or more). Gone, or somewhere else, is a refusal: the look at its place was a look
    at where it used to be (2026-12-08)."""
    if enabled is not True:
        return {"ok": False, "reason": "target_disabled" if enabled is False else "target_state_unknown"}
    if offscreen is not False:
        return {"ok": False, "reason": "target_offscreen" if offscreen else "target_state_unknown"}
    if not bounds or len(bounds) != 4 or bounds[2] - bounds[0] < 2 or bounds[3] - bounds[1] < 2:
        return {"ok": False, "reason": "visibility_uncertain"}
    if blocking_dialog is not None:
        return {"ok": False, "reason": "blocked_by_dialog", "by": {"name": str(blocking_dialog)[:80]}}
    state = (on_top or {}).get("state")
    if state == "covered":
        return {"ok": False, "reason": "target_covered", "on_top": on_top}
    if state != "clear":
        return {"ok": False, "reason": "visibility_uncertain", "on_top": on_top}
    if bounds_after is not _MISSING:
        if not bounds_after:
            return {"ok": False, "reason": "target_gone"}
        if not _same_box(bounds, bounds_after, slack=2):
            return {"ok": False, "reason": "target_moving"}
    return {"ok": True, "bounds": list(bounds)}


def interaction_check_live(iuia, element, handle, name: str = "") -> dict:
    try:
        enabled = bool(element.CurrentIsEnabled)
        offscreen = bool(element.CurrentIsOffscreen)
        nm = name or str(element.CurrentName or "")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": f"target_state_unknown:{type(exc).__name__}"}
    bounds = _element_bounds(element)
    blocking = None
    try:
        root = iuia.ElementFromHandle(int(handle))
        d = _blocking_dialog(iuia, element, _open_dialogs(iuia, root))
        if d is not None:
            try:
                blocking = str(d.CurrentName or "") or "(dialog)"
            except Exception:  # noqa: BLE001
                blocking = "(dialog)"
    except Exception as exc:  # noqa: BLE001 - not knowing whether a dialog is open is a refusal
        return {"ok": False, "reason": f"dialog_state_unknown:{type(exc).__name__}"}
    looked = bool(bounds and blocking is None and enabled and not offscreen)
    on_top = what_is_on_top(handle, bounds, nm, element=element) if looked else {}
    after = _MISSING
    if looked:
        try:
            after = _element_bounds(element) if not bool(element.CurrentIsOffscreen) else None
        except Exception:  # noqa: BLE001 - gone while it was looked at
            after = None
    return interaction_verdict(enabled=enabled, offscreen=offscreen, bounds=bounds,
                               blocking_dialog=blocking, on_top=on_top, bounds_after=after)


def interaction_check(iuia, element, handle, name: str = "") -> dict:
    """{ok, reason, ...}: the control is enabled, on screen, not outside an open dialog, and is
    what lies on top at its place. Unknown is a refusal."""
    fn = INTERACTION.get("check") or interaction_check_live
    try:
        return fn(iuia, element, handle, name)
    except Exception as exc:  # noqa: BLE001 - not knowing is a refusal
        return {"ok": False, "reason": f"interaction_unknown:{type(exc).__name__}"}


def dialog_blocks_box(handle, bounds, *, screen: bool = True) -> bool:
    """Is a dialog open in the page with `bounds` outside it? Used where there is no element to
    walk from (a candidate read another way, a target seen in a picture). Not knowing whether
    a dialog is open counts as blocked. `screen=False`: the bounds are not screen pixels -
    then any open dialog blocks."""
    try:
        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        boxes = [_element_bounds(d) for d in _open_dialogs(iuia, root)]
    except Exception:  # noqa: BLE001
        return True
    boxes = [x for x in boxes if x]
    if not boxes:
        return False
    if not screen or not (isinstance(bounds, (list, tuple)) and len(bounds) == 4):
        return True
    l, t_, r, bt = (int(v) for v in bounds)
    return not any(d[0] <= l and d[1] <= t_ and d[2] >= r and d[3] >= bt for d in boxes)


def _first_part_with_box(iuia, element):
    """The first part of a control that reports no box of its own (an option laid out
    through its children), or None."""
    try:
        from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

        inner = element.FindAll(TreeScope_Descendants, iuia.CreateTrueCondition())
        for i in range(min(inner.Length, 12)):
            part = inner.GetElement(i)
            if _element_bounds(part):
                return part
    except Exception:  # noqa: BLE001
        return None
    return None


# ---- which field has the keyboard (2026-11-30, G5: the page moved the focus while text was typed,
# and the rest of the text went into 備註) ------------------------------------------------------
def focused_identity(expected_window) -> dict[str, Any]:
    """The element that has the keyboard focus in `expected_window`: {available, runtime_id,
    role, name, bounds} or {available: False, reason}."""
    if not comtypes_available():
        return {"available": False, "reason": "comtypes_missing"}
    try:
        element = _uia().GetFocusedElement()
        if not element:
            return {"available": False, "reason": "no_focused_element"}
        owner = _owning_window(element)
        if not owner:
            return {"available": False, "reason": "focus_window_unknown"}
        if expected_window and owner != int(expected_window):
            return {"available": False, "reason": "focus_outside_target"}
        return {"available": True, "runtime_id": _runtime_id(element),
                "role": _CONTROLTYPE_ROLE.get(int(element.CurrentControlType), ""),
                "name": str(element.CurrentName or ""), "bounds": _element_bounds(element)}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"uia_error:{type(exc).__name__}"}


def focus_is(expected_window, runtime_id: str) -> str:
    """'' when the keyboard focus is on the element with this RuntimeId (or inside it) in
    `expected_window`; else why not. Asked before every character typed."""
    if not runtime_id:
        return "focus_identity_unknown"
    if not comtypes_available():
        return "focus_unknown:comtypes_missing"
    try:
        iuia = _uia()
        element = iuia.GetFocusedElement()
        if not element:
            return "no_focused_element"
        owner = _owning_window(element)
        if not owner:
            return "focus_window_unknown"
        if expected_window and owner != int(expected_window):
            return "focus_outside_target"
        walker = iuia.ControlViewWalker
        node = element
        for _ in range(6):
            if node is None:
                break
            if _runtime_id(node) == runtime_id:
                return ""
            node = walker.GetParentElement(node)
        return "focus_moved"
    except Exception as exc:  # noqa: BLE001 - not knowing where the focus is stops typing
        return f"focus_unknown:{type(exc).__name__}"


def value_of(handle, runtime_id: str) -> dict[str, Any]:
    """The value of THE element with this RuntimeId in the window's page (not whatever has
    the focus): {available, value} or {available: False, reason}."""
    if not runtime_id:
        return {"available": False, "reason": "no_identity"}
    if not full_tree_available() or not handle:
        return {"available": False, "reason": "page_document_backend_unavailable"}
    try:
        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"available": False, "reason": "no_root"}
        for document in _page_documents(iuia, root):
            found, cached = _descendants(iuia, document)
            for i in range(found.Length):
                element = found.GetElement(i)
                if _runtime_id(element, cached=cached) == runtime_id:
                    if _is_password(element):
                        return {"available": False, "reason": "password_field"}
                    value = _element_href(element)
                    if not value:
                        try:
                            from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

                            parts = element.FindAll(TreeScope_Descendants, iuia.CreateTrueCondition())
                            value = "".join(str(parts.GetElement(j).CurrentName or "")
                                            for j in range(min(parts.Length, 200))
                                            if int(parts.GetElement(j).CurrentControlType) == 50020)
                        except Exception:  # noqa: BLE001
                            value = ""
                    return {"available": True, "value": str(value or "")}
        return {"available": False, "reason": "field_not_found"}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"uia_error:{type(exc).__name__}"}


def _node_key(node) -> tuple:
    try:
        r = node.CurrentBoundingRectangle
        return (str(node.CurrentName or ""), int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:  # noqa: BLE001
        return ()


def _role_of(node) -> str:
    try:
        return str(node.CurrentLocalizedControlType or "")
    except Exception:  # noqa: BLE001
        return ""


def set_page_element_value(handle: str, descriptor: dict, text: str) -> dict[str, Any]:
    """Set a page field; a COM error is retried once, the field found afresh.

    A freshly loaded Google Form redraws its title box as the first text goes in: three
    live runs out of five lost the first fill to a COMError, and the model then filled
    the whole form one field per round (2026-10-21). Writing the same text again is
    harmless - the value is replaced, not added to."""
    r = _set_page_element_value_once(handle, descriptor, text)
    if str(r.get("error") or "").startswith("error:COMError"):
        import time

        time.sleep(0.6)
        r = _set_page_element_value_once(handle, descriptor, text)
    return r


# How long a written value is given to show in the field. A page that answers the input
# event (re-renders the field, moves the focus, formats the text) shows the value a moment
# later; read once at once, a value that WAS stored came back 「not taken」 (H02, held-out
# run 2026-11-30). Only reading: nothing is written again.
READ_BACK_WAIT_S = 1.0
_READ_BACK_GAP_S = 0.08


def _read_back(value_pattern, wanted: str, *, wait_s: float | None = None,
               clock=None, sleep=None) -> str:
    """The field's value, looked at again until it reads what was written or the wait ends."""
    import time as _time

    clock = clock or _time.monotonic
    sleep = sleep or _time.sleep
    deadline = clock() + (READ_BACK_WAIT_S if wait_s is None else wait_s)
    actual = str(value_pattern.CurrentValue or "")
    while actual != wanted and clock() < deadline:
        sleep(_READ_BACK_GAP_S)
        actual = str(value_pattern.CurrentValue or "")
    return actual


def _set_page_element_value_once(handle: str, descriptor: dict, text: str) -> dict[str, Any]:
    """Set one uniquely resolved editable control in the active web Document.

    The target is resolved again from role/name/automation-id/bounds, focused through
    UIA, written through ValuePattern, then read back. It never types into whichever
    desktop window happens to own the keyboard focus.
    """
    if not full_tree_available() or not handle:
        return {"success": False, "error": "page_document_backend_unavailable"}
    try:
        import comtypes  # type: ignore
        from comtypes.gen.UIAutomationClient import (  # type: ignore
            IUIAutomationValuePattern, TreeScope_Descendants)

        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"success": False, "error": "no_root"}
        matches: list[tuple[int, Any, dict]] = []
        seen: set[str] = set()
        # Every page document, each element once (an iframe's document is also listed on
        # its own), on screen or not: a same-named field below the fold is a second one.
        for document_index, document in enumerate(_page_documents(iuia, root)):
            doc_id = _runtime_id(document)
            if doc_id and doc_id in seen:
                continue
            if doc_id:
                seen.add(doc_id)
            found, cached = _descendants(iuia, document)
            for element_index in range(found.Length):
                element = found.GetElement(element_index)
                node = _node(element, f"live:{document_index}:{element_index}", cached=cached)
                if not node:
                    continue
                rid = node.get("runtime_id") or ""
                if rid:
                    if rid in seen:
                        continue
                    seen.add(rid)
                score = _descriptor_match_score(node, descriptor)
                if score >= 5:
                    matches.append((score, element, node))
        if not matches:
            return {"success": False, "error": "editable_target_not_found"}
        matches.sort(key=lambda item: item[0], reverse=True)
        if len(matches) > 1 and matches[0][0] == matches[1][0]:
            return {"success": False, "error": "ambiguous_editable_target",
                    "candidate_count": len([m for m in matches if m[0] == matches[0][0]])}
        if not matches[0][2].get("visible", True) or not matches[0][2].get("enabled", True):
            return {"success": False, "error": "editable_target_not_available"}
        _, element, node = matches[0]
        if _is_password(element):
            # Never a password, whatever the caller asked (app/safety/credential_guard).
            return {"success": False, "error": "password_entry_refused"}
        from app.browser import account_challenge

        if account_challenge.is_code_field(str(node.get("name") or ""), str(node.get("role") or "edit")):
            # Never an account verification code (app/safety/credential_guard).
            return {"success": False, "error": "verification_code_entry_refused"}
        # A field that offers choices as you type (a type-ahead) is reported with what the
        # page offered BEFORE the text went in, so the caller can tell what the text brought.
        suggests = _suggests(element)
        check = interaction_check(iuia, element, handle, str(node.get("name") or ""))
        if not check.get("ok"):
            return {"success": False, "error": "editable_target_not_available", "reason": check.get("reason"),
                    "on_top": check.get("on_top"), "by": check.get("by")}
        offered_before = _offered_now(iuia, root) if suggests else []
        input_gate.dispatch("uia_set_focus", "windows_uia_bridge.py:1477", lambda: element.SetFocus())
        # Whether the cursor really went there: a rich editor can ignore SetFocus, and
        # typing by hand afterwards would land in the field the cursor was left in. It is
        # never clicked into here (2026-11-30, G8: a text entry also sent a mouse click
        # nobody declared): a field that does not take the focus is said so.
        focus_on_target = _focus_within(iuia, element)
        pattern = element.GetCurrentPattern(_VALUE_PATTERN_ID)
        if not pattern:
            return {"success": False, "error": "value_pattern_unavailable",
                    "focus_on_target": focus_on_target, "runtime_id": str(node.get("runtime_id") or "")}
        value_pattern = pattern.QueryInterface(IUIAutomationValuePattern)
        if bool(value_pattern.CurrentIsReadOnly):
            return {"success": False, "error": "editable_target_read_only"}
        if suggests and focus_on_target:
            # Not written the silent way: a type-ahead looks its choices up from what is
            # TYPED, and a value set behind its back read back fine and was thrown away
            # (Facebook's 「類別」 stayed empty for three minutes, 2026-11-10). The cursor
            # is in it; the caller types as a person does.
            return {"success": True, "verified": False, "actual_value": str(value_pattern.CurrentValue or ""),
                    "target": node, "error": "", "focus_on_target": True,
                    "suggests": True, "typed": False, "offered_before": offered_before}
        input_gate.dispatch("uia_set_value", "windows_uia_bridge.py:1502", lambda: value_pattern.SetValue(str(text or "")))
        actual = _read_back(value_pattern, str(text or ""))
        return {
            "success": actual == str(text or ""),
            "verified": actual == str(text or ""),
            "actual_value": actual,
            "target": node,
            "error": "" if actual == str(text or "") else "value_verification_failed",
            "focus_on_target": focus_on_target,
            "suggests": suggests, "typed": True, "offered_before": offered_before,
            "runtime_id": str(node.get("runtime_id") or ""),
            "value_sent": True, "path": "uia_value",
        }
    except Exception as exc:  # noqa: BLE001
        logger_warn(f"uia_set_value_error:{type(exc).__name__}")
        return {"success": False, "error": f"error:{type(exc).__name__}"}


_SELECTION_PATTERN_ID = 10001
_EXPAND_COLLAPSE_PATTERN_ID = 10005
_LIST_CT = 50008
_LIST_ITEM_CT = 50007
_MENU_ITEM_CT = 50011
_COMBO_CT = 50003
_CHOOSER_ROLES = {"list", "combobox", "listbox"}


def _live_chooser(iuia, handle: str, descriptor: dict):
    """The one live list / combobox in the page documents that is the one a read described:
    by its RuntimeId when the read had one; else the same name and AutomationId, told apart
    by place when several share them. An unnamed list with no AutomationId is only it at its
    place. Never 「the first one」, which changed another question's type."""
    from app.browser import page_element

    root = iuia.ElementFromHandle(int(handle))
    if not root:
        return None
    want = page_element.identity(descriptor)
    rows: list[dict] = []
    for ct in (_LIST_CT, _COMBO_CT):
        found, _whole = _whole_page_rows(iuia, root, iuia.CreatePropertyCondition(30003, ct))
        rows += found
    if want.runtime_id:
        hits = [r for r in rows if r["runtime_id"] == want.runtime_id
                and r["name"] == want.name and r["automation_id"] == want.automation_id]
        return hits[0]["element"] if len(hits) == 1 else None
    named = [r for r in rows if r["name"] == want.name and r["automation_id"] == want.automation_id]
    near = [r for r in named if want.bounds and r["bounds"]
            and abs(int(r["bounds"][0]) - want.bounds[0]) <= 12 and abs(int(r["bounds"][1]) - want.bounds[1]) <= 12]
    if len(near) == 1:
        return near[0]["element"]
    if len(named) == 1 and not near and (want.name or want.automation_id):
        return named[0]["element"]
    return None


def _options_under(iuia, scope, label: str):
    """List / menu items under `scope` named `label` (exact first, then contained)."""
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

    exact, partial = [], []
    for ct in (_LIST_ITEM_CT, _MENU_ITEM_CT):
        found = scope.FindAll(TreeScope_Descendants, iuia.CreatePropertyCondition(30003, ct))
        for i in range(found.Length):
            el = found.GetElement(i)
            name = str(el.CurrentName or "").strip()
            if name == label:
                exact.append(el)
            elif label and label in name:
                partial.append(el)
    return exact or partial


def _options_in_page(iuia, handle: str, label: str):
    """Options named `label` anywhere in the page's documents (a popup list can be drawn
    outside its list's own subtree) - never in the browser's own menus and bars - each
    element once."""
    root = iuia.ElementFromHandle(int(handle))
    if not root:
        return []
    out, seen = [], set()
    for document in _page_documents(iuia, root):
        for el in _options_under(iuia, document, label):
            rid = _runtime_id(el)
            if rid and rid in seen:
                continue
            if rid:
                seen.add(rid)
            out.append(el)
    return out


def _list_shows(iuia, handle: str, descriptor: dict, label: str) -> bool:
    """Whether the list now SHOWS `label`: its visible text, or its selection."""
    from comtypes.gen.UIAutomationClient import (  # type: ignore
        IUIAutomationSelectionPattern, TreeScope_Descendants)

    chooser = _live_chooser(iuia, handle, descriptor)
    if chooser is None:
        return False
    try:
        texts = chooser.FindAll(TreeScope_Descendants, iuia.CreatePropertyCondition(30003, 50020))
        shown = [str(texts.GetElement(i).CurrentName or "").strip() for i in range(texts.Length)
                 if not texts.GetElement(i).CurrentIsOffscreen]
        if label in shown:
            return True
        spat = chooser.GetCurrentPattern(_SELECTION_PATTERN_ID)
        if spat:
            chosen = spat.QueryInterface(IUIAutomationSelectionPattern).GetCurrentSelection()
            return any(str(chosen.GetElement(i).CurrentName or "").strip() == label
                       for i in range(chosen.Length))
    except Exception:  # noqa: BLE001
        return False
    return False


def _open_chooser(chooser, handle: str) -> bool:
    try:
        from comtypes.gen.UIAutomationClient import IUIAutomationExpandCollapsePattern  # type: ignore

        pat = chooser.GetCurrentPattern(_EXPAND_COLLAPSE_PATTERN_ID)
        if pat:
            input_gate.dispatch("uia_expand", "windows_uia_bridge.py:1622", lambda: pat.QueryInterface(IUIAutomationExpandCollapsePattern).Expand())
            return True
        r = chooser.CurrentBoundingRectangle
        from app.desktop import input_controller

        clicked = input_controller.click_screen(int((r.left + r.right) / 2), int((r.top + r.bottom) / 2),
                                                expect_window=int(handle))
        return bool(clicked.get("success"))
    except Exception:  # noqa: BLE001
        return False


def _option_names(iuia, scope) -> list[str]:
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

    names: list[str] = []
    for ct in (_LIST_ITEM_CT, _MENU_ITEM_CT):
        found = scope.FindAll(TreeScope_Descendants, iuia.CreatePropertyCondition(30003, ct))
        for i in range(found.Length):
            name = str(found.GetElement(i).CurrentName or "").strip()
            if name and name not in names:
                names.append(name[:60])
    return names


_ARIA_ROLE_ID = 30101              # UIA_AriaRolePropertyId
_OPTION_ROLES = ("option", "menuitem", "menuitemradio", "menuitemcheckbox", "treeitem")


def _offered_now(iuia, scope) -> list[str]:
    """The choices on screen now: named, visible options / menu items. A navigation list's
    items (role listitem) are not choices."""
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

    names: list[str] = []
    for ct in (_LIST_ITEM_CT, _MENU_ITEM_CT):
        found = scope.FindAll(TreeScope_Descendants, iuia.CreatePropertyCondition(30003, ct))
        for i in range(found.Length):
            try:
                el = found.GetElement(i)
                name = str(el.CurrentName or "").strip()
                if not name or bool(el.CurrentIsOffscreen):
                    continue
                role = str(el.GetCurrentPropertyValue(_ARIA_ROLE_ID) or "").lower()
                if role and role not in _OPTION_ROLES:
                    continue
            except Exception:  # noqa: BLE001 - gone while the list was redrawn
                continue
            if name[:60] not in names:
                names.append(name[:60])
    return names


_LEAVE_TITLE_RE = re.compile(r"^\s*(?:要?離開(?:這個)?網站嗎|leave (?:this )?site)\s*[？?]?\s*$", re.I)
_LEAVE_WORDS = frozenset({"離開", "leave"})
_CANCEL_WORDS = frozenset({"取消", "cancel"})
_WINDOW_CT = 50032
_BUTTON_CT = 50000


def _inside_a_document(iuia, element, root) -> bool:
    """Is `element` part of a web page (under a page Document), not the browser's own UI?"""
    try:
        walker = iuia.ControlViewWalker
        node, hops = walker.GetParentElement(element), 0
        while node is not None and hops < 60:
            if int(node.CurrentControlType) == _DOCUMENT_CT:
                return True
            if iuia.CompareElements(node, root):
                return False
            node, hops = walker.GetParentElement(node), hops + 1
    except Exception:  # noqa: BLE001 - unknown: treated as the page's (never pressed)
        return True
    return False


def leave_site_prompt(handle: str, *, press: bool = False) -> dict[str, Any]:
    """The browser's OWN 「要離開網站嗎？」 / 「Leave site?」 prompt in THIS window - shown when
    a window holding unsaved page input is asked to close (2026-12-07: a closing work window
    stayed open behind it). Found by its title on a window element that is not part of any
    page, holding exactly one 離開 / Leave and one 取消 / Cancel button. press=True presses
    離開 by UIA Invoke (no mouse, no key). Whether unsaved input may be thrown away is the
    CALLER's decision (job_window / work_window); this only finds and presses."""
    if not full_tree_available() or not handle:
        return {"found": False, "pressed": False, "reason": "uia_unavailable"}
    try:
        from comtypes.gen.UIAutomationClient import IUIAutomationInvokePattern, TreeScope_Descendants  # type: ignore

        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        windows = root.FindAll(TreeScope_Descendants, iuia.CreatePropertyCondition(30003, _WINDOW_CT))
        prompts = [windows.GetElement(i) for i in range(windows.Length)
                   if _LEAVE_TITLE_RE.match(str(windows.GetElement(i).CurrentName or ""))]
        prompts = [p for p in prompts if not _inside_a_document(iuia, p, root)]
        if not prompts:
            return {"found": False, "pressed": False, "reason": "no_prompt"}
        if len(prompts) != 1:
            return {"found": True, "pressed": False, "reason": "several_prompts"}
        found = prompts[0].FindAll(TreeScope_Descendants, iuia.CreatePropertyCondition(30003, _BUTTON_CT))
        buttons = [(str(found.GetElement(i).CurrentName or "").strip().lower(), found.GetElement(i))
                   for i in range(found.Length)]
        leave = [b for n, b in buttons if n in _LEAVE_WORDS]
        cancel = [b for n, b in buttons if n in _CANCEL_WORDS]
        if len(leave) != 1 or len(cancel) != 1:
            return {"found": True, "pressed": False, "reason": "buttons_not_as_expected"}
        if not press:
            return {"found": True, "pressed": False, "reason": ""}
        pattern = leave[0].GetCurrentPattern(_INVOKE_PATTERN_ID)
        if not pattern:
            return {"found": True, "pressed": False, "reason": "not_pressable"}
        # Answering the browser's own prompt of a window being closed is cleanup, like the
        # close itself (input_gate.cleanup).
        input_gate.cleanup("leave_site_prompt", str(handle),
                           lambda: pattern.QueryInterface(IUIAutomationInvokePattern).Invoke())
        return {"found": True, "pressed": True, "reason": ""}
    except input_gate.OwnerInterrupt:
        raise
    except Exception as exc:  # noqa: BLE001
        logger_warn(f"uia_leave_prompt_error:{type(exc).__name__}")
        return {"found": False, "pressed": False, "reason": f"error:{type(exc).__name__}"}


def offered_options(handle: str) -> list[str]:
    """The choices the page is offering right now (a type-ahead's list after typing)."""
    if not full_tree_available() or not handle:
        return []
    try:
        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        return _offered_now(iuia, root) if root else []
    except Exception as exc:  # noqa: BLE001
        logger_warn(f"uia_offered_error:{type(exc).__name__}")
        return []


def _names_mentioning(iuia, handle: str, label: str) -> set[str]:
    """Names in the page that hold `label`, other than the offered options and their own
    text: what a chosen value leaves behind (「移除運動和休閒」 beside a chip)."""
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

    names: set[str] = set()
    root = iuia.ElementFromHandle(int(handle))
    docs = root.FindAll(TreeScope_Descendants, iuia.CreatePropertyCondition(30003, _DOCUMENT_CT))
    for d in range(min(docs.Length, 4)):
        found = docs.GetElement(d).FindAll(TreeScope_Descendants, iuia.CreateTrueCondition())
        for i in range(found.Length):
            try:
                el = found.GetElement(i)
                name = str(el.CurrentName or "").strip()
                if label not in name or int(el.CurrentControlType) in (_LIST_ITEM_CT, _MENU_ITEM_CT, 50020):
                    continue
            except Exception:  # noqa: BLE001
                continue
            names.add(name[:80])
    return names


def _field_holds(chooser, label: str) -> bool:
    """A single-value type-ahead shows its choice as the field's own value."""
    value = _field_value(chooser)
    return bool(value) and (value == label or label in value or (len(value) >= 2 and value in label))


def _option_box(iuia, option) -> tuple[list | None, bool]:
    """The option's box, and whether it is the option's OWN box (an option laid out through
    its children has none: the first child that has one stands in)."""
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

    rect = _element_bounds(option)
    if rect:
        return rect, True
    inner = option.FindAll(TreeScope_Descendants, iuia.CreateTrueCondition())
    return next((b for b in (_element_bounds(inner.GetElement(i)) for i in range(min(inner.Length, 12))) if b),
                None), False


def click_option_problem(*, name: str, label: str, offscreen, enabled, box, box_again) -> str:
    """'' when a real click on an offered option may go; otherwise why not. Pure.

    The actionability a click needs before it is sent (the checks Playwright makes before its
    own mouse click): the option is exactly the one asked for, on screen, enabled, has a box,
    and the box did not move between two reads (a list still opening or re-sorting moves its
    rows, and the click would land on the row that took its place)."""
    if label and _plain_name(name) != _plain_name(label):
        return "option_name_not_exact"          # 「軟體公司」 is not 「軟體」: never clicked for it
    if offscreen:
        return "option_offscreen"
    if enabled is False:
        return "option_disabled"
    if not box:
        return "option_has_no_box"
    if not box_again or not _same_box(box, box_again, slack=2):
        return "option_moving"
    return ""


def _click_option(iuia, option, handle: str, *, label: str = "", why: list | None = None) -> bool:
    """A real mouse click on an offered option, for a list that does not take a press made
    through accessibility (Facebook's type-ahead listens for the mouse going down; Invoke
    there sends a synthetic click it ignores). Only after the checks a click needs
    (`click_option_problem`), and only where the option itself is what lies on top at the
    point (`what_is_on_top`: Chrome answers a hit test from a cache, so it is asked until two
    answers agree - a single ask could name the row checked before), in the browser window
    itself; the box is read once more right before the click. `why` gets the outcome."""
    def said(reason: str, ok: bool = False) -> bool:
        if why is not None:
            why.append(reason)
        return ok

    import time

    try:
        name = str(option.CurrentName or "").strip()
        offscreen = bool(option.CurrentIsOffscreen)
        enabled = bool(option.CurrentIsEnabled)
    except Exception:  # noqa: BLE001 - an option gone mid-look is not clicked
        return said("option_unreadable")
    box, own = _option_box(iuia, option)
    time.sleep(0.12)
    box_again = _option_box(iuia, option)[0] if box else None
    problem = click_option_problem(name=name, label=label, offscreen=offscreen, enabled=enabled,
                                   box=box, box_again=box_again)
    if problem:
        return said(problem)
    top = what_is_on_top(handle, box, name if own else "", element=option)
    if top.get("state") != "clear":
        return said("option_" + str(top.get("state") or "unknown") + ":" +
                    str(top.get("reason") or (top.get("by") or {}).get("role") or ""))
    x, y = (top.get("point") or [(box[0] + box[2]) // 2, (box[1] + box[3]) // 2])[:2]
    if not _same_box(box, _option_box(iuia, option)[0], slack=2):
        return said("option_moved_before_click")
    from app.desktop import input_controller

    clicked = input_controller.click_screen(int(x), int(y), expect_window=int(handle))
    if not clicked.get("success"):
        return said("click_" + str(clicked.get("reason") or "not_sent"))
    return said("clicked", True)


_STATE_PROPERTIES = {"selected": 30079,      # SelectionItem.IsSelected
                     "expanded": 30070,      # ExpandCollapse.ExpandCollapseState
                     "toggled": 30086}       # Toggle.ToggleState


def _own_state(element) -> dict[str, Any]:
    """What the control itself says about its state (selected / expanded / toggled), where it
    says anything. A property it does not have is left out, never guessed."""
    out: dict[str, Any] = {}
    for key, prop in _STATE_PROPERTIES.items():
        try:
            value = element.GetCurrentPropertyValue(prop)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(value, bool):
            out[key] = value
        elif isinstance(value, int):
            out[key] = int(value)
    return out


def _container_kind(iuia, element) -> str:
    try:
        parent = iuia.ControlViewWalker.GetParentElement(element)
        return _CONTROLTYPE_ROLE.get(int(parent.CurrentControlType), "") if parent else ""
    except Exception:  # noqa: BLE001
        return ""


def _found_again(iuia, handle: str, *, name: str, role: str, bounds, automation_id: str,
                 runtime_id: str, moved_ok: bool) -> dict[str, Any]:
    root = iuia.ElementFromHandle(int(handle))
    if not root:
        return {"ok": False, "error": "no_root"}
    found: dict = {}
    for attempt in range(4 if moved_ok else 1):
        if attempt:
            import time

            time.sleep(0.4)
        found = _locate(iuia, root, name=name, role=role, bounds=bounds,
                        automation_id=automation_id, runtime_id=runtime_id, moved_ok=moved_ok)
        if found.get("ok") or found.get("error") == "ambiguous_page_element":
            break
    return found


def page_element_state(handle: str, *, name: str, role: str, bounds, automation_id: str = "",
                       runtime_id: str = "", moved_ok: bool = False) -> dict[str, Any]:
    """THE control a read described (found as invoke_page_element finds it), read only: its
    own state and the kind of what holds it. Nothing is pressed or moved."""
    if not full_tree_available() or not handle:
        return {"ok": False, "error": "backend_unavailable"}
    if _ROLE_CONTROLTYPE.get(str(role or "").lower()) is None:
        return {"ok": False, "error": "target_not_describable"}
    try:
        iuia = _uia()
        found = _found_again(iuia, handle, name=name, role=role, bounds=bounds, automation_id=automation_id,
                             runtime_id=runtime_id, moved_ok=moved_ok)
        if not found.get("ok"):
            return {"ok": False, "error": found.get("error") or "page_element_not_found"}
        element = found["element"]
        return {"ok": True, "state": _own_state(element), "container": _container_kind(iuia, element),
                "bounds": found["row"].get("bounds")}
    except Exception as exc:  # noqa: BLE001 - not readable is said as that
        return {"ok": False, "error": f"error:{type(exc).__name__}"}


def real_click_page_element(handle: str, *, name: str, role: str, bounds, automation_id: str = "",
                            runtime_id: str = "", moved_ok: bool = False) -> dict[str, Any]:
    """A real mouse click on ONE page control, for a control that ignores a press made through
    accessibility. The control is found again on the page as it is NOW (`_locate`: never the
    read's old point), must pass the same interaction check as every press (not covered, not
    behind a dialog, on screen, enabled), and is clicked only through `_click_option`'s checks
    - its name exactly the one read, on screen, enabled, the same box on two reads, itself what
    lies on top at the point (asked until two hit tests agree), in this browser window, the box
    read once more right before the click. A control with no name is never clicked this way.
    Returns {success, how: "mouse", why} - `why` says which check refused, or "clicked"."""
    if not full_tree_available() or not handle:
        return {"success": False, "error": "backend_unavailable"}
    if not " ".join(str(name or "").split()):
        return {"success": False, "error": "unnamed_control"}
    if _ROLE_CONTROLTYPE.get(str(role or "").lower()) is None:
        return {"success": False, "error": "target_not_describable"}
    try:
        iuia = _uia()
        found = _found_again(iuia, handle, name=name, role=role, bounds=bounds, automation_id=automation_id,
                             runtime_id=runtime_id, moved_ok=moved_ok)
        if not found.get("ok"):
            return {"success": False, "error": found.get("error") or "page_element_not_found",
                    "count": found.get("count", 0)}
        element = found["element"]
        check = interaction_check(iuia, element, handle, name)
        if not check.get("ok"):
            return {"success": False, "error": "target_not_available", "reason": check.get("reason"),
                    "on_top": check.get("on_top"), "by": check.get("by")}
        why: list = []
        clicked = _click_option(iuia, element, handle, label=" ".join(str(name).split()), why=why)
        return {"success": bool(clicked), "how": "mouse", "why": why[-1] if why else "",
                **({} if clicked else {"error": "real_click_refused"})}
    except Exception as exc:  # noqa: BLE001
        logger_warn(f"uia_real_click_error:{type(exc).__name__}")
        return {"success": False, "error": f"error:{type(exc).__name__}"}


def list_page_options(handle: str, descriptor: dict) -> dict[str, Any]:
    """The options of a page's list / dropdown and what it shows now.

    In the owner's Chrome browser_get_options answered needs_richer_page_access, so a
    form question's 「參加人數」 choices could not be looked at and the turn ended
    PARTIAL on that refusal (2026-10-21). The options under the list are read; when a
    closed list holds none, it is opened, the items that APPEARED are read (a popup
    lives outside the list's own subtree), and it is closed again."""
    if not full_tree_available() or not handle:
        return {"success": False, "error": "page_document_backend_unavailable"}
    import time

    try:
        iuia = _uia()
        chooser = _live_chooser(iuia, handle, descriptor)
        if chooser is None:
            return {"success": False, "error": "chooser_not_found"}
        current = _list_choice(chooser)
        names = _option_names(iuia, chooser)
        opened = False
        if not names:
            root = iuia.ElementFromHandle(int(handle))
            before = set(_option_names(iuia, root))
            opened = _open_chooser(chooser, handle)
            if opened:
                time.sleep(0.6)
                names = [n for n in _option_names(iuia, root) if n not in before]
        if opened:
            _close_chooser(chooser, handle)
        return {"success": bool(names), "options": names, "current": current,
                "error": "" if names else "no_options_read"}
    except Exception as exc:  # noqa: BLE001
        logger_warn(f"uia_options_error:{type(exc).__name__}")
        return {"success": False, "error": f"error:{type(exc).__name__}"}


def _close_chooser(chooser, handle: str = "") -> None:
    """Close a list opened only to read it: Collapse, else Esc - only while the browser
    is the window in front, or the key would go to whatever window is."""
    try:
        from comtypes.gen.UIAutomationClient import IUIAutomationExpandCollapsePattern  # type: ignore

        pat = chooser.GetCurrentPattern(_EXPAND_COLLAPSE_PATTERN_ID)
        if pat:
            input_gate.dispatch("uia_collapse", "windows_uia_bridge.py:1781", lambda: pat.QueryInterface(IUIAutomationExpandCollapsePattern).Collapse())
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        import ctypes

        front = int(ctypes.windll.user32.GetAncestor(ctypes.windll.user32.GetForegroundWindow(), 2) or 0)
        if not handle or front != int(handle):
            return
        from app.browser import existing_browser_executor as ex

        ex.press("Escape")
    except Exception:  # noqa: BLE001
        pass


def select_in_page_list(handle: str, descriptor: dict, label: str) -> dict[str, Any]:
    """Choose `label` in a page list; a COM error is retried once, found afresh.

    Right after a question is typed, a Google Form redraws it and the list found a
    moment before is gone (COMError, 2026-10-21: the batch stopped and the model went
    back to one field per round). Choosing the same option again is harmless."""
    r = _select_in_page_list_once(handle, descriptor, label)
    if str(r.get("error") or "").startswith("error:COMError"):
        import time

        time.sleep(0.6)
        # The first try may have pressed the option before the list went stale: pressed
        # again, a multi-select option would turn back off. Look first.
        try:
            if _list_shows(_uia(), handle, descriptor, label):
                return {"success": True, "verified": True, "selected": label, "how": "already_shown"}
        except Exception:  # noqa: BLE001
            pass
        r = _select_in_page_list_once(handle, descriptor, label)
    return r


def _select_in_page_list_once(handle: str, descriptor: dict, label: str) -> dict[str, Any]:
    """Choose `label` in a page's list / dropdown (a native select, or an ARIA listbox
    such as a Google Form's 「問題類型」) through UI Automation - no mouse, no keys.

    It had no implementation in the owner's browser: every 「選簡答」 answered
    needs_richer_page_access and the form kept its multiple-choice questions. The
    option is selected by name (SelectionItem; Invoke as the fallback), opening the
    list first when its options are not in the tree, and the selection is read back:
    verified only when the option reports itself selected, or the list now shows it."""
    if not full_tree_available() or not handle:
        return {"success": False, "error": "page_document_backend_unavailable"}
    label = str(label or "").strip()
    if not label:
        return {"success": False, "error": "no_option_named"}
    import time

    try:
        from comtypes.gen.UIAutomationClient import (  # type: ignore
            IUIAutomationExpandCollapsePattern, IUIAutomationInvokePattern,
            IUIAutomationSelectionItemPattern, IUIAutomationSelectionPattern)

        iuia = _uia()
        chooser = _live_chooser(iuia, handle, descriptor)
        if chooser is None:
            return {"success": False, "error": "chooser_not_found"}
        check = interaction_check(iuia, chooser, handle, "")
        if not check.get("ok"):
            return {"success": False, "error": "chooser_not_available", "reason": check.get("reason")}

        def find_options():
            found = _options_under(iuia, chooser, label)
            # A popup can be rendered outside the list's own subtree.
            return found or _options_in_page(iuia, handle, label)

        def press(option) -> str:
            # PRESS first: SelectionItem.Select was accepted by a Google Form and changed
            # nothing; Invoke on the option is what switched the question type.
            inv = option.GetCurrentPattern(_INVOKE_PATTERN_ID)
            if inv:
                input_gate.dispatch("uia_invoke", "windows_uia_bridge.py:1855", lambda: inv.QueryInterface(IUIAutomationInvokePattern).Invoke())
                return "invoke"
            sel = option.GetCurrentPattern(_SELECTION_ITEM_PATTERN_ID)
            if sel:
                input_gate.dispatch("uia_select", "windows_uia_bridge.py:1859", lambda: sel.QueryInterface(IUIAutomationSelectionItemPattern).Select())
                return "selection_item"
            return ""

        # A type-ahead keeps its choice outside the list: as the field's value, or as a chip
        # beside it (「移除運動和休閒」). What already mentioned the option is not evidence.
        try:
            mentioned = _names_mentioning(iuia, handle, label)
        except Exception:  # noqa: BLE001
            mentioned = None
        # Only what CHANGED counts (2026-12-07, live on Facebook's 「建立粉絲專頁」): a
        # type-ahead is first typed into (runtime_router._fill_suggesting_field), so its own
        # value already held 「軟體」 before any option was pressed - and that typed search text
        # was read back as the choice. The press was reported verified, the click that would
        # have chosen it was skipped, and the page held no chosen category. What the list or
        # the field showed BEFORE the press is not evidence of it.
        try:
            held_before = _field_holds(chooser, label)
        except Exception:  # noqa: BLE001
            held_before = True                  # unknown: never taken as evidence
        try:
            shown_before = _list_shows(iuia, handle, descriptor, label)
        except Exception:  # noqa: BLE001
            shown_before = True
        if shown_before and not held_before:
            # A plain list that already shows it: chosen already (pressing again could turn a
            # multi-select option back off). Never for a field that holds typed words.
            return {"success": True, "verified": True, "selected": label, "how": "already_shown"}

        def shows() -> bool:
            for i in range(8):                  # the page redraws the list after a change
                time.sleep(0.25)
                if not shown_before and _list_shows(iuia, handle, descriptor, label):
                    return True
                try:
                    live = _live_chooser(iuia, handle, descriptor)
                    if not held_before and live is not None and _field_holds(live, label):
                        return True
                    if mentioned is not None and i in (2, 5, 7) and \
                            _names_mentioning(iuia, handle, label) - mentioned:
                        return True
                except Exception:  # noqa: BLE001 - redrawing: looked at again
                    continue
            return False

        verified, how = False, ""
        tries: list[str] = []       # what each way did, said back (one live run must say it all)
        # A closed list's options sit in the tree, reported visible, and pressing one
        # while the list is closed does nothing (measured: 詳答 on a Google Form). So:
        # press; if the page does not show it and the option is still offered, click it
        # as a person would (a list that listens for the mouse going down never hears a
        # press made through accessibility) - only where the option itself is under the
        # point; then open the list (Expand, else one click held to the browser window)
        # and press once more.
        for attempt in ("press", "click", "open"):
            if attempt == "open":
                if not _open_chooser(chooser, handle):
                    tries.append("open:not_opened")
                    break
                time.sleep(0.8)
            options = find_options()
            if not options:
                tries.append(attempt + ":no_option")
                continue
            close = sorted({str(o.CurrentName or "").strip() for o in options})
            if len(close) == 1 and len({_runtime_id(o) or str(n) for n, o in enumerate(options)}) > 1:
                # Two options with this very name: which one is not known.
                return {"success": False, "error": "ambiguous_option", "option": label, "offered": close}
            if len(close) > 1:
                # Several choices hold these words and none is exactly them: which one is
                # the caller's to say, not 「the first」.
                return {"success": False, "error": "ambiguous_option", "option": label, "offered": close[:20]}
            if attempt == "click":
                said: list[str] = []
                if not _click_option(iuia, options[0], handle, label=label, why=said):
                    tries.append("click:" + (said[-1] if said else "not_clicked"))
                    continue
                how = "mouse"
            else:
                pressed = press(options[0])
                how = pressed or how
                if pressed:
                    tries.append(attempt + ":" + pressed)
            if not how:
                return {"success": False, "error": "option_not_selectable", "option": label, "tries": tries}
            if shows():
                verified = True
                tries.append(attempt + ":shown")
                break
            tries.append(attempt + ":not_shown")
        if not how:
            # Nothing is chosen in its place: the caller is told what the page offers.
            return {"success": False, "error": "option_not_found", "option": label, "tries": tries,
                    "offered": _offered_now(iuia, iuia.ElementFromHandle(int(handle)))[:20]}
        return {"success": True, "verified": verified, "selected": label, "how": how, "tries": tries}
    except Exception as exc:  # noqa: BLE001
        logger_warn(f"uia_select_error:{type(exc).__name__}")
        return {"success": False, "error": f"error:{type(exc).__name__}"}


def web_content_links(handle: str, *, max_links: int = 60) -> dict[str, Any]:
    """Extract clickable LINKS from the Chrome Renderer/Document subtree — the real
    web-content candidates. Returns {available, source, links:[{ref,role,name,bounds,
    clickable_point,href,visible}], reason}. available=False (honest) when the
    document subtree / COM backend isn't there, so the caller uses MSAA/keyboard/vision."""
    if not full_tree_available() or not handle:
        return {"available": False, "links": [], "reason": "no_com_backend_or_handle"}
    try:
        import comtypes  # type: ignore
        from comtypes.gen.UIAutomationClient import (TreeScope_Children,  # type: ignore
                                                     TreeScope_Descendants)
        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"available": False, "links": [], "reason": "no_root"}
        # Find the Document (web content) element(s) and scope the link search to them
        # so chrome toolbar/menu links don't pollute the page candidate_pool.
        doc_cond = iuia.CreatePropertyCondition(30003, _DOCUMENT_CT)  # UIA_ControlTypePropertyId
        docs = root.FindAll(TreeScope_Descendants, doc_cond)
        roots = [docs.GetElement(i) for i in range(min(docs.Length, 4))] or [root]
        link_cond = iuia.CreatePropertyCondition(30003, _HYPERLINK_CT)
        links: list[dict] = []
        seen = set()
        for di, droot in enumerate(roots):
            found = droot.FindAll(TreeScope_Descendants, link_cond)
            for i in range(min(found.Length, max_links * 2)):
                e = found.GetElement(i)
                node = _node(e, f"link:{di}:{i}")
                if not node or not node["name"].strip():
                    continue
                if not node["clickable_point"] or not node["visible"]:
                    continue
                key = (node["name"].strip(), tuple(node["bounds"] or []))
                if key in seen:
                    continue
                seen.add(key)
                node["href"] = _element_href(e)
                links.append(node)
                if len(links) >= max_links:
                    break
            if len(links) >= max_links:
                break
        return {"available": bool(links), "source": "uia_document", "links": links,
                "reason": "uia_document_links" if links else "no_links_in_document"}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "links": [], "reason": f"error:{type(e).__name__}"}


# Control types whose Name carries readable page prose (headings/paragraphs/list text
# all surface as Text or as named Document/Group/ListItem nodes in Chrome's a11y tree).
_TEXT_CT = 50020


def _clean_run(s: str) -> str:
    return " ".join((s or "").split())


# Button, hyperlink, list item, group, data item, tree item, custom, tab item: the
# kinds of node whose NAME is often the content itself.
_INFO_CARRYING_CT = (50000, 50005, 50007, 50026, 50029, 50024, 50025, 50019)
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def read_page_text(handle: str, *, max_chars: int = 12000,
                   max_nodes: int = 4000) -> dict[str, Any]:
    """Extract the READABLE prose of the page from the Document (web-content) subtree
    via UIA — locally, no screenshot, no cloud, no clicking. Chrome exposes visible
    text as Text controls under the Document element; we collect them in tree order,
    drop chrome-toolbar/duplicate/empty runs, and join into paragraphs.

    Returns {available, text, text_len, truncated, source, reason}. available=False
    (honest) when the COM backend or a Document subtree isn't there, so the caller
    can fall through to Vision — never a stop, never a fabricated page."""
    if not full_tree_available() or not handle:
        return {"available": False, "text": "", "reason": "no_com_backend_or_handle"}
    try:
        from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

        iuia = _uia()
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"available": False, "text": "", "reason": "no_root"}
        doc_cond = iuia.CreatePropertyCondition(30003, _DOCUMENT_CT)
        docs = root.FindAll(TreeScope_Descendants, doc_cond)
        roots = [docs.GetElement(i) for i in range(min(docs.Length, 4))]
        if not roots:
            return {"available": False, "text": "", "reason": "no_document_subtree"}
        runs: list[str] = []
        seen: set[str] = set()
        total_chars = 0
        for droot in roots:
            # Every node, in page order: the facts on many pages sit in the NAME of a
            # button, link or card, not in a text node. Google Maps' 「開車 37 分
            # 26.9 公里 途經國道1號」 is a button; reading text nodes only gave 130
            # characters of chrome and the answer was looked up on the web instead.
            found, cached = _descendants(iuia, droot, on_screen=True)
            joined = ""
            for i in range(min(found.Length, max_nodes)):
                e = found.GetElement(i)
                try:
                    if bool(e.CachedIsOffscreen if cached else e.CurrentIsOffscreen):
                        continue
                    ct = int(e.CachedControlType if cached else e.CurrentControlType)
                    run = _clean_run((e.CachedName if cached else e.CurrentName) or "")
                except Exception:  # noqa: BLE001
                    continue
                if ct == _TEXT_CT:
                    if len(run) < 2:
                        continue
                elif ct in _INFO_CARRYING_CT:
                    # A container's name repeats its children's text; only one that
                    # says something new and carries a fact (a number) is kept.
                    if len(run) < 6 or not any(ch.isdigit() for ch in run) or run in joined:
                        continue
                    # The account button (「Google 帳戶： 名字 (信箱)」) is the owner's
                    # identity, not the page's content; it is not passed on.
                    if _EMAIL_RE.search(run):
                        continue
                else:
                    continue
                key = run.lower()
                if key in seen:
                    continue
                seen.add(key)
                runs.append(run)
                joined += "\n" + run
                total_chars += len(run) + 1
                if total_chars >= max_chars:
                    break
            if total_chars >= max_chars:
                break
        text = "\n".join(runs).strip()
        if not text:
            return {"available": False, "text": "", "reason": "no_text_in_document"}
        truncated = len(text) > max_chars
        return {"available": True, "source": "uia_document_text", "text": text[:max_chars],
                "text_len": min(len(text), max_chars), "truncated": truncated,
                "reason": "uia_document_text"}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "text": "", "reason": f"error:{type(e).__name__}"}


_EDIT_CONTROL_TYPE = 50004          # UIA_EditControlTypeId
_DOCUMENT_CONTROL_TYPE = 50030      # UIA_DocumentControlTypeId


def address_bar_url(handle: str | int) -> dict[str, Any]:
    """The URL the user can see, read from the browser's own address bar.

    Everything downstream was guessing at the page's identity from the window
    title: a hardcoded list of six site names, which matched 「Google」 in every
    Chrome window's title suffix, could not name ChatGPT at all, and could never
    match a Chinese page title to a latin domain. The address bar states the URL
    outright, and Chrome exposes it to UIA like any other Edit control.

    Generic: the omnibox is the wide Edit control sitting in the browser chrome,
    above the page document. No site and no locale string decides this.
    """
    if not full_tree_available() or not handle:
        return {"ok": False, "url": "", "reason": "uia_backend_unavailable"}
    try:
        from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

        uia = _uia()
        element = uia.ElementFromHandle(int(handle))
        if element is None:
            return {"ok": False, "url": "", "reason": "window_not_found"}
        found = element.FindAll(TreeScope_Descendants, uia.CreateTrueCondition())
        document_top = None
        edits = []
        for i in range(found.Length):
            e = found.GetElement(i)
            try:
                ctype = e.CurrentControlType
                bounds = _element_bounds(e)
            except Exception:  # noqa: BLE001
                continue
            if not bounds:
                continue
            if ctype == _DOCUMENT_CONTROL_TYPE:
                top = bounds[1]
                document_top = top if document_top is None else min(document_top, top)
            elif ctype == _EDIT_CONTROL_TYPE:
                edits.append((bounds, e))
        if not edits:
            return {"ok": False, "url": "", "reason": "no_edit_controls"}
        limit = document_top if document_top is not None else 200
        above = [(b, e) for b, e in edits if b[1] < limit]
        if not above:
            return {"ok": False, "url": "", "reason": "no_chrome_edit"}
        # The omnibox is the widest of them; page fields live below the document top.
        above.sort(key=lambda pair: (pair[0][2] - pair[0][0]), reverse=True)
        value = _element_href(above[0][1])
        if not value:
            return {"ok": False, "url": "", "reason": "address_bar_empty"}
        shown = str(value).strip()
        url = shown
        scheme_shown = "://" in shown or shown.startswith("about:")
        if url and not scheme_shown:
            # Chrome hides BOTH http:// and https:// in the omnibox, so the scheme added here
            # is a guess. `shown` is what the bar really says; a check that must know the
            # scheme reads `shown` and `scheme_shown`, never this guess (2026-11-28: a plain
            # http page of 127.0.0.1 came back as https and stopped a live session).
            url = "https://" + url
        return {"ok": True, "url": url, "shown": shown, "scheme_shown": scheme_shown, "reason": ""}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "url": "", "reason": f"error:{type(exc).__name__}"}
