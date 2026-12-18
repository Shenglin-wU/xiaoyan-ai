"""Act: one real, visible input to the window - and only when it lands where it was meant.

The window is brought to the front first and must BE in front; it must still be where it
was when it was looked at (a moved window means the look is stale); a click goes only to a
point that window owns (input_controller.click_screen(expect_window=)). Anything else sends
nothing and says why - an input that might land elsewhere is never sent.
"""

from __future__ import annotations

from typing import Callable, Optional

from app.visual_action.observe import screen_point


def _front_is(hwnd: int) -> bool:
    import ctypes

    u = ctypes.windll.user32
    fg = u.GetForegroundWindow()
    return bool(fg) and (int(fg) == hwnd or int(u.GetAncestor(fg, 2) or 0) == hwnd)


def act(obs: dict, step: dict, *, cancelled: Optional[Callable[[], bool]] = None,
        before_input: Optional[Callable[[], None]] = None) -> dict:
    """{'sent': bool, 'marked': bool, 'method', 'point'?, 'reason'?}. `before_input` is called
    right before the input itself (the run ledger is written there, on disk first)."""
    marked = {"v": False}

    def mark() -> None:
        if before_input:
            before_input()
        marked["v"] = True

    from app.desktop import input_controller
    from app.desktop.drivers import windows_uia as win
    from app.visual_bench import capture

    from app.visual_action import action_gate

    if not action_gate.cleared(step):
        return {"sent": False, "reason": "consequential_step_not_cleared_by_the_gate"}
    hwnd = int(obs["hwnd"])
    if cancelled and cancelled():
        return {"sent": False, "reason": "cancelled_before_input"}
    if not win.exists(str(hwnd)):
        return {"sent": False, "reason": "window_gone"}
    if list(capture.window_rect(hwnd)) != list(obs["rect"]):
        return {"sent": False, "reason": "window_moved_since_the_look"}
    # Never take the foreground from the owner (M10-B): one plain request at most, and none
    # while the owner is using another window; refused means nothing is sent, no retry.
    from app.visual_action import desktop_owner

    ok, why = desktop_owner.may_bring_forward(hwnd)
    if not ok:
        return {"sent": False, "reason": why}
    if cancelled and cancelled():
        return {"sent": False, "reason": "cancelled_before_input"}
    action = step.get("action")
    if action == "type":
        from app.desktop.drivers import keyboard

        pt = screen_point(obs, step.get("bounds"))
        if not pt or input_controller.window_at(*pt) != hwnd:
            return {"sent": False, "reason": "field_not_on_the_window"}
        mark()
        if not input_controller.click_screen(*pt, expect_window=hwnd).get("success"):
            return {"sent": False, "marked": True, "reason": "click_not_sent"}
        if step.get("mode") == "append":
            keys = keyboard.press_key("ctrl+end") and keyboard.press_key("enter")
        else:
            keys = keyboard.press_key("ctrl+a")
        text = step.get("text") or ""
        n = 0
        if keys:
            # Full-width punctuation typed key by key goes through the Chinese IME and lands
            # out of order (「週末市集，！歡迎來逛」, measured 2026-11-24). The browser executor's
            # rule and paste are reused: pasted, with the owner's clipboard given back whole.
            from app.browser import existing_browser_executor as ex

            n = ex._paste(text, hwnd) if ex._wants_paste(text) else 0
            if not n:
                n = keyboard.send_text(text, window=hwnd)
        ok = n == len(text)
        return {"sent": ok, "marked": True, "method": f"type:{step.get('mode')}", "point": list(pt),
                "chars": n, **({} if ok else {"reason": "typing_interrupted"})}
    if action == "key":
        mark()
        ok = input_controller.press(step["key"]).get("success")
        return {"sent": bool(ok), "marked": True, "method": f"key:{step['key']}",
                **({} if ok else {"reason": "key_not_sent"})}
    pt = screen_point(obs, step.get("bounds"))
    if not pt:
        return {"sent": False, "reason": "no_point"}
    if input_controller.window_at(*pt) != hwnd:
        return {"sent": False, "reason": "point_not_on_the_window", "point": list(pt)}
    mark()
    if action == "double_click":
        r = input_controller.double_click_screen(*pt)
    else:
        r = input_controller.click_screen(*pt, expect_window=hwnd)
    return {"sent": bool(r.get("success")), "marked": True, "method": f"mouse:{action}", "point": list(pt),
            **({} if r.get("success") else {"reason": r.get("reason") or "click_not_sent"})}
