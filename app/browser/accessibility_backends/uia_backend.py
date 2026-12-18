"""UIA accessibility backend (開發指令: 低資源本機瀏覽器 §五.1, §十二).

Reading delegates to windows_uia_bridge (the low-level UIA driver). This backend
also implements Accessibility ACTIVATION on a candidate WITHOUT a coordinate click:
re-find the Hyperlink in the Document subtree by accessible name, then InvokePattern
(§十二.1), else SetFocus + Enter (§十二.2). Coordinate click stays as a later
fallback in the action loop.
"""

from __future__ import annotations

from app.runtime import input_gate  # every UIA action passes the owner-input gate

from typing import Any, Optional

from app.browser import windows_uia_bridge as uia

source = "uia"
_INVOKE_PATTERN_ID = 10000
_CONTROLTYPE_PROP = 30003
_DOCUMENT_CT = 50030
_HYPERLINK_CT = 50005


def available() -> bool:
    return uia.full_tree_available()


def links(handle: str) -> dict[str, Any]:
    r = uia.web_content_links(handle)
    return {"available": bool(r.get("available")), "source": source,
            "links": r.get("links", []), "reason": r.get("reason", "")}


def _doc_roots(iuia, root):
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

    cond = iuia.CreatePropertyCondition(_CONTROLTYPE_PROP, _DOCUMENT_CT)
    docs = root.FindAll(TreeScope_Descendants, cond)
    roots = [docs.GetElement(i) for i in range(min(docs.Length, 4))]
    return roots or [root]


def _find_link(iuia, roots, name: str, bounds: Optional[list]):
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

    cond = iuia.CreatePropertyCondition(_CONTROLTYPE_PROP, _HYPERLINK_CT)
    target = (name or "").strip()
    for dr in roots:
        found = dr.FindAll(TreeScope_Descendants, cond)
        for i in range(min(found.Length, 300)):
            e = found.GetElement(i)
            try:
                nm = (e.CurrentName or "").strip()
            except Exception:  # noqa: BLE001
                continue
            if nm and nm == target:
                return e
    return None


def invoke(handle: str, *, name: str, bounds: Optional[list] = None) -> dict[str, Any]:
    """Activate a link by Accessibility Invoke, else SetFocus+Enter. Returns
    {success, method, reason}. No coordinate click here (that is a later fallback)."""
    if not available() or not handle or not (name or "").strip():
        return {"success": False, "reason": "uia_invoke_unavailable"}
    try:
        iuia = uia._uia()  # noqa: SLF001 — shared UIA factory
        root = iuia.ElementFromHandle(int(handle))
        if not root:
            return {"success": False, "reason": "no_root"}
        # THE link: the one of that name at that place, or - with no place given - the only
        # one of that name on the whole page. It took the first link of the name, and a second
        # one was never refused (UIA identity fix, 2026-11-28).
        has_place = isinstance(bounds, (list, tuple)) and len(bounds) == 4
        found = uia._locate(iuia, root, name=name, role="link",  # noqa: SLF001
                            bounds=list(bounds) if has_place else None, moved_ok=not has_place)
        if not found.get("ok"):
            return {"success": False, "reason": found.get("error") or "element_not_found"}
        e = found["element"]
        check = uia.interaction_check(iuia, e, handle, name)
        if not check.get("ok"):
            return {"success": False, "reason": f"target_not_available:{check.get('reason')}"}
        # 1) InvokePattern
        try:
            from comtypes.gen.UIAutomationClient import (  # type: ignore
                IUIAutomationInvokePattern)
            pat = e.GetCurrentPattern(_INVOKE_PATTERN_ID)
            if pat:
                input_gate.dispatch("uia_invoke", "uia_backend.py:85", lambda: pat.QueryInterface(IUIAutomationInvokePattern).Invoke())
                return {"success": True, "method": "uia_invoke"}
        except Exception:  # noqa: BLE001
            pass
        # 2) SetFocus + Enter
        try:
            from app.desktop.drivers import keyboard
            input_gate.dispatch("uia_set_focus", "uia_backend.py:92", lambda: e.SetFocus())
            keyboard.press_key("Enter")
            return {"success": True, "method": "setfocus_enter"}
        except Exception:  # noqa: BLE001
            pass
        return {"success": False, "reason": "invoke_failed"}
    except Exception as ex:  # noqa: BLE001
        return {"success": False, "reason": f"error:{type(ex).__name__}"}
