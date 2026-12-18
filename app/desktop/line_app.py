"""LINE on this computer, driven through its own accessibility tree (no model rounds).

Sending one message used to take the model a dozen steps - open LINE, read the window, a
click that missed (the friend was scrolled out of the list), the search box, a double click,
typing, reading back, typing again - and each step was a model round (live test,
2026-11-09). What LINE exposes makes it a short, checked sequence instead:

- every chat opens in its own window, titled with the chat's name;
- the main window has a search box 「搜尋聊天和訊息」, and each chat in the list is a button
  named 「name, members, last message, date」;
- the message box 「輸入訊息」 takes text through UIA's Value pattern and reads it back;
- a sent message appears in the chat as an element named 「text, 上午 10:51」.

Nothing here decides whether to send: the caller asks the owner first.
"""

from __future__ import annotations

from app.runtime import input_gate  # every UIA action passes the owner-input gate

import time
from typing import Any

PROCESS = "line.exe"
SEARCH_BOX = "搜尋聊天和訊息"
MESSAGE_BOX = "輸入訊息"
_EDIT, _BUTTON = 50004, 50000          # UIA control types
_NAME, _CONTROL_TYPE = 30005, 30003    # UIA property ids


def _windows() -> list[dict]:
    from app.desktop.drivers import windows_uia as win

    return [w for w in win.list_windows() if str(w.get("process_name") or "").lower() == PROCESS]


def chat_window(name: str) -> str:
    """The open chat window for this chat (LINE titles it with the chat's name)."""
    for w in _windows():
        if str(w.get("title") or "").strip() == name.strip():
            return str(w.get("window_handle") or "")
    return ""


def main_window() -> str:
    for w in _windows():
        if str(w.get("title") or "").strip() == "LINE":
            return str(w.get("window_handle") or "")
    return ""


def _find(handle: str, name: str = "", control_type: int = 0, *, all_: bool = False):
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

    from app.browser import windows_uia_bridge as uia

    iuia = uia._uia()
    root = iuia.ElementFromHandle(int(handle))
    conds = []
    if name:
        conds.append(iuia.CreatePropertyCondition(_NAME, name))
    if control_type:
        conds.append(iuia.CreatePropertyCondition(_CONTROL_TYPE, control_type))
    cond = conds[0] if len(conds) == 1 else iuia.CreateAndCondition(conds[0], conds[1])
    found = root.FindAll(TreeScope_Descendants, cond)
    if all_:
        return [found.GetElement(i) for i in range(found.Length)]
    # THE box of that name: it took the first one, and a second was never refused (UIA
    # identity fix, 2026-11-28). None when there is not exactly one.
    return found.GetElement(0) if found.Length == 1 else None


def _set_value(element, text: str) -> bool:
    from comtypes.gen.UIAutomationClient import IUIAutomationValuePattern  # type: ignore

    input_gate.dispatch("uia_set_focus", "line_app.py:74", lambda: element.SetFocus())
    vp = element.GetCurrentPattern(10002).QueryInterface(IUIAutomationValuePattern)
    input_gate.dispatch("uia_set_value", "line_app.py:76", lambda: vp.SetValue(text))
    for _ in range(6):
        if (vp.CurrentValue or "") == text:
            return True
        time.sleep(0.08)
    return False


def _value(element) -> str:
    from comtypes.gen.UIAutomationClient import IUIAutomationValuePattern  # type: ignore

    try:
        vp = element.GetCurrentPattern(10002).QueryInterface(IUIAutomationValuePattern)
        return str(vp.CurrentValue or "")
    except Exception:  # noqa: BLE001
        return ""


def _chat_buttons(main: str, name: str) -> list:
    """The chat-list entries whose chat name (the part before the first comma) is `name`."""
    out = []
    for el in _find(main, control_type=_BUTTON, all_=True):
        try:
            label = str(el.CurrentName or "")
        except Exception:  # noqa: BLE001
            continue
        if label.split(",")[0].strip() == name.strip():
            out.append(el)
    return out


def open_chat(name: str) -> dict[str, Any]:
    """Find the chat by LINE's own search box and open its window.

    {ok, handle} or {ok: False, reason: line_not_running | no_search_box | not_found |
    ambiguous | did_not_open}."""
    handle = chat_window(name)
    if handle:
        return {"ok": True, "handle": handle, "opened": False}
    main = main_window()
    if not main:
        return {"ok": False, "reason": "line_not_running"}
    from app.desktop import worker
    from app.desktop.drivers import windows_uia as win

    win.focus(main)
    box = _find(main, SEARCH_BOX, _EDIT)
    if not box:
        return {"ok": False, "reason": "no_search_box"}
    _set_value(box, name)
    matches: list = []
    for _ in range(12):                       # the list filters as LINE searches
        time.sleep(0.25)
        matches = _chat_buttons(main, name)
        if matches:
            break
    if len(matches) != 1:
        _set_value(box, "")
        return {"ok": False, "reason": "not_found" if not matches else "ambiguous",
                "count": len(matches)}
    rect = matches[0].CurrentBoundingRectangle
    x, y = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
    if worker._point_off_its_window((x, y), main):
        _set_value(box, "")
        return {"ok": False, "reason": "not_found", "count": 0}
    from app.desktop import input_controller

    input_controller.double_click_screen(x, y)
    for _ in range(20):
        time.sleep(0.2)
        handle = chat_window(name)
        if handle:
            break
    _set_value(box, "")                       # LINE's list as the owner left it
    if not handle:
        return {"ok": False, "reason": "did_not_open"}
    return {"ok": True, "handle": handle, "opened": True}


def put_message(handle: str, text: str) -> bool:
    """The chat's message box holds exactly `text` (the whole box replaced, read back)."""
    box = _find(handle, MESSAGE_BOX, _EDIT)
    return bool(box) and _set_value(box, text)


def _focus_in_message_box(handle: str) -> bool:
    try:
        from app.browser import windows_uia_bridge as uia

        box = _find(handle, MESSAGE_BOX, _EDIT)
        if box is None:
            return False
        iuia = uia._uia()  # noqa: SLF001
        if uia._focus_within(iuia, box):  # noqa: SLF001
            return True
        input_gate.dispatch("uia_set_focus", "line_app.py:171", lambda: box.SetFocus())
        time.sleep(0.1)
        return bool(uia._focus_within(iuia, box))  # noqa: SLF001
    except Exception:  # noqa: BLE001 - not knowing is not 「in the box」
        return False


def box_text(handle: str) -> str:
    box = _find(handle, MESSAGE_BOX, _EDIT)
    return _value(box) if box else ""


def _shown(handle: str, text: str) -> int:
    """How many messages in the chat read `text` (named 「text, 上午 10:51」)."""
    n = 0
    from app.browser import windows_uia_bridge as uia

    for e in uia.elements_for_window(handle).get("elements") or []:
        label = str(e.get("name") or "")
        if label.startswith(text + ",") or label == text:
            n += 1
    return n


def send(handle: str, text: str) -> dict[str, Any]:
    """Press Enter in the chat window and check the message is in the chat now.

    {sent: True} only when the box emptied AND one more message with that text shows."""
    from app.desktop.drivers import keyboard
    from app.desktop.drivers import windows_uia as win

    if box_text(handle) != text:
        return {"sent": False, "reason": "box_changed"}
    before = _shown(handle, text)
    if not win.focus(handle):
        return {"sent": False, "reason": "chat_not_in_front"}
    fg = win.get_foreground() or {}
    if str(fg.get("window_handle") or "") != str(handle):
        return {"sent": False, "reason": "chat_not_in_front"}
    if not _focus_in_message_box(handle):
        # Enter goes to whatever has the keyboard: only into the message box (UIA identity
        # fix, 2026-11-28).
        return {"sent": False, "reason": "focus_not_in_message_box"}
    keyboard.press_key("Enter")
    for _ in range(15):
        time.sleep(0.2)
        if box_text(handle) == "" and _shown(handle, text) > before:
            return {"sent": True}
    return {"sent": False, "reason": "not_seen_in_chat", "pressed": True}
