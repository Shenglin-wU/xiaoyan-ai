"""Generic browser action recovery (開發指令 §3-4).

When a click is blocked (e.g. ``<html> intercepts pointer events`` from an
overlay/loading mask/cookie banner), 小言 must not just re-snapshot or retry the
SAME plain click three times. It runs an ordered, SITE-AGNOSTIC recovery:

  inspect blockers → wait for the overlay to clear (bounded, not blind) →
  scrollIntoView → focus → normal click → (submit button) Enter / Space /
  requestSubmit → DOM dispatch click → JavaScript click (last) —
  verifying a real page change after EVERY alternative.

This module owns only the decision logic (classification + ordering + the
verify-after-each / stop-on-success rule), which is pure and unit-testable. The
Playwright operations are injected through a ``ctx`` object whose
``execute_step(step)`` performs one strategy and returns
``{executed, verified, evidence, note}``. There is NO per-site selector anywhere.
"""

from __future__ import annotations

from typing import Any, Protocol

# Click-failure taxonomy (開發指令 §3).
POINTER_INTERCEPTED = "pointer_intercepted"
OVERLAY_PRESENT = "overlay_present"
ANIMATION_IN_PROGRESS = "animation_in_progress"
STALE_ELEMENT = "stale_element"
ELEMENT_MOVED = "element_moved"
AMBIGUOUS_ELEMENT = "ambiguous_element"
DISABLED_ELEMENT = "disabled_element"
OFFSCREEN_ELEMENT = "offscreen_element"
FRAME_MISMATCH = "frame_mismatch"
NAVIGATION_IN_PROGRESS = "navigation_in_progress"
POPUP_BLOCKING = "popup_blocking"
VERIFICATION_FAILED = "verification_failed"
TIMEOUT = "timeout"
CLICK_FAILED = "click_failed"
ELEMENT_NOT_FOUND = "element_not_found"

# Errors a generic recovery can plausibly resolve. The rest (stale / not-found /
# disabled / ambiguous) need a fresh snapshot or a candidate choice instead.
RECOVERABLE = {
    POINTER_INTERCEPTED, OVERLAY_PRESENT, ANIMATION_IN_PROGRESS, OFFSCREEN_ELEMENT,
    ELEMENT_MOVED, NAVIGATION_IN_PROGRESS, POPUP_BLOCKING, TIMEOUT,
}

# Strategy step names (executed by ctx.execute_step).
WAIT_AND_RETRY = "wait_overlay_then_click"
KEYBOARD_ENTER = "keyboard_enter"
KEYBOARD_SPACE = "keyboard_space"
REQUEST_SUBMIT = "request_submit"
DOM_DISPATCH_CLICK = "dom_dispatch_click"
JS_CLICK = "js_click"


class RecoveryCtx(Protocol):
    def execute_step(self, step: str) -> dict[str, Any]:  # pragma: no cover - interface
        ...


def classify_click_error(message: str) -> str:
    """Map a Playwright error message to a failure type (pure, testable)."""
    m = (message or "").lower()
    if "intercept" in m:
        return POINTER_INTERCEPTED
    if "not attached" in m or "detached" in m or "element is not attached" in m:
        return STALE_ELEMENT
    if "no node found" in m or "not found" in m or "no element" in m:
        return ELEMENT_NOT_FOUND
    if "navigat" in m:
        return NAVIGATION_IN_PROGRESS
    if "outside of the viewport" in m or "not in the viewport" in m or "scroll" in m:
        return OFFSCREEN_ELEMENT
    if "disabled" in m:
        return DISABLED_ELEMENT
    if "timeout" in m or "exceeded" in m:
        # A bare timeout on a visible element is almost always an obstacle
        # (overlay/animation) — recover rather than give up.
        return TIMEOUT
    return CLICK_FAILED


def is_recoverable(error_type: str) -> bool:
    return error_type in RECOVERABLE


def strategy_order(is_submit: bool) -> list[str]:
    """The ordered recovery strategies. Submit-like buttons also try keyboard /
    form submission before falling back to DOM/JS dispatch."""
    order = [WAIT_AND_RETRY]
    if is_submit:
        order += [KEYBOARD_ENTER, KEYBOARD_SPACE, REQUEST_SUBMIT]
    order += [DOM_DISPATCH_CLICK, JS_CLICK]
    return order


def recover_click(ctx: RecoveryCtx, *, is_submit: bool, initial_error: str) -> dict:
    """Run the ordered recovery, verifying after each alternative. Stops at the
    first strategy that produces a verified page change. Never retries the same
    plain click; never reports success without verification.

    Returns:
      {recovered, strategy_used, verified, initial_error, recovery_attempts,
       verification_evidence, final_error}
    """
    attempts: list[dict] = []
    for step in strategy_order(is_submit):
        try:
            res = ctx.execute_step(step)
        except Exception as e:  # noqa: BLE001 — a failed strategy must not abort recovery
            attempts.append({"strategy": step, "executed": False, "verified": False,
                             "note": f"{type(e).__name__}: {e}"})
            continue
        executed = bool(res.get("executed"))
        verified = bool(res.get("verified"))
        attempts.append({
            "strategy": step, "executed": executed, "verified": verified,
            "evidence": res.get("evidence", []),
            "note": res.get("note", "") or (
                "verification_failed" if executed and not verified else ""),
        })
        if verified:
            return {"recovered": True, "strategy_used": step, "verified": True,
                    "initial_error": initial_error, "recovery_attempts": attempts,
                    "verification_evidence": res.get("evidence", []), "final_error": ""}
    return {"recovered": False, "strategy_used": None, "verified": False,
            "initial_error": initial_error, "recovery_attempts": attempts,
            "verification_evidence": [],
            "final_error": VERIFICATION_FAILED if attempts else initial_error}
