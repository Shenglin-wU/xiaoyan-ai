"""Click recovery for the user's OWN browser, where there is no DOM to fall back on.

action_recovery covers the bundled Chromium: its last resorts are a DOM dispatch
and a JavaScript click, and neither exists here. On the default runtime — the
browser the user already has open, driven through UIA and coordinates — a click
that changed nothing simply stopped. That is the gap between 「it decided
correctly」 and 「it got it done」.

What IS available in a visible window, in order of how little it can go wrong:

  settle_and_recheck   the page may still have been loading; look again before
                       concluding the click did nothing
  scroll_into_view     a control under a sticky header or footer receives the
                       click at the wrong place
  offset_click         an overlay covering the centre of a wide control still
                       leaves its edges reachable
  keyboard_activate    focus the control and press Enter — LAST, and only when
                       the focused element is the one we meant

Keyboard activation is last on purpose. In a real browser Enter can submit a form
the user never asked to send, so it runs only when the focused element's name
matches the target: a blind Enter is exactly the kind of side effect this project
refuses to take on someone's behalf.

Like action_recovery, this module owns only the decision logic — ordering, the
verify-after-each rule, and when to stop. The window operations are injected, so
it is pure and testable without a browser.
"""

from __future__ import annotations

from typing import Any, Protocol

SETTLE_AND_RECHECK = "settle_and_recheck"
SCROLL_INTO_VIEW = "scroll_into_view"
OFFSET_CLICK = "offset_click"
KEYBOARD_ACTIVATE = "keyboard_activate"

# Failures where trying again differently is sensible. A missing target or a
# refusal is not one of them: re-clicking nothing is still nothing.
_RECOVERABLE = {"", "no_effect", "verification_failed", "click_not_verified",
                "element_not_visible", "obscured", "timeout"}


class VisibleClickCtx(Protocol):
    """Window operations, injected so the decisions above stay testable."""

    def execute_step(self, step: str) -> dict[str, Any]:
        """Run one strategy. Returns {executed, verified, evidence?, note?}."""


def is_recoverable(error_type: str) -> bool:
    return str(error_type or "") in _RECOVERABLE


def strategy_order(*, has_bounds: bool, can_confirm_focus: bool) -> list[str]:
    """Which alternatives are worth trying for this target.

    An offset click needs the control's bounds to aim at, and keyboard activation
    needs a way to confirm what is focused — without that it is a blind Enter.
    """
    order = [SETTLE_AND_RECHECK, SCROLL_INTO_VIEW]
    if has_bounds:
        order.append(OFFSET_CLICK)
    if can_confirm_focus:
        order.append(KEYBOARD_ACTIVATE)
    return order


def recover(ctx: VisibleClickCtx, *, has_bounds: bool, can_confirm_focus: bool,
            initial_error: str = "") -> dict[str, Any]:
    """Try the alternatives in order, verifying after each, stopping at the first
    that produces a real change. Never reports success without evidence."""
    attempts: list[dict] = []
    for step in strategy_order(has_bounds=has_bounds, can_confirm_focus=can_confirm_focus):
        try:
            result = ctx.execute_step(step)
        except Exception as exc:  # noqa: BLE001 - one failed strategy must not end recovery
            attempts.append({"strategy": step, "executed": False, "verified": False,
                             "note": f"{type(exc).__name__}"})
            continue
        executed, verified = bool(result.get("executed")), bool(result.get("verified"))
        attempts.append({
            "strategy": step, "executed": executed, "verified": verified,
            "evidence": result.get("evidence", []),
            "note": result.get("note", "") or (
                "verification_failed" if executed and not verified else ""),
        })
        if verified:
            return {"recovered": True, "strategy_used": step, "verified": True,
                    "initial_error": initial_error, "recovery_attempts": attempts,
                    "verification_evidence": result.get("evidence", []), "final_error": ""}
    return {"recovered": False, "strategy_used": "", "verified": False,
            "initial_error": initial_error, "recovery_attempts": attempts,
            "verification_evidence": [],
            "final_error": "click_not_recovered_in_visible_window"}
