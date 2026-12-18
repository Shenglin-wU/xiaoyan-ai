"""On the user's own browser, a click that changed nothing simply stopped.

action_recovery covers the bundled Chromium, and its last resorts are a DOM
dispatch and a JavaScript click — neither exists in a window driven through UIA
and coordinates. So the default runtime, the one the product is actually for, had
no recovery at all: the gap between deciding correctly and getting it done.

Keyboard activation is last and conditional on purpose. Enter in a real browser
can submit a form the user never asked to send.
"""

from __future__ import annotations

import pytest

from app.browser import visible_click_recovery as recovery


class _Ctx:
    """Succeeds on one named strategy; records what was tried."""

    def __init__(self, succeeds_on: str = ""):
        self.succeeds_on = succeeds_on
        self.tried: list[str] = []

    def execute_step(self, step: str) -> dict:
        self.tried.append(step)
        hit = step == self.succeeds_on
        return {"executed": True, "verified": hit,
                "evidence": ["title_changed"] if hit else []}


def test_the_cheapest_alternative_is_tried_first():
    """Looking again costs nothing and the page may just have been slow."""
    order = recovery.strategy_order(has_bounds=True, can_confirm_focus=True)
    assert order[0] == recovery.SETTLE_AND_RECHECK
    assert order[-1] == recovery.KEYBOARD_ACTIVATE, "the one with side effects goes last"


def test_it_stops_at_the_first_thing_that_worked():
    ctx = _Ctx(succeeds_on=recovery.SCROLL_INTO_VIEW)
    result = recovery.recover(ctx, has_bounds=True, can_confirm_focus=True)

    assert result["recovered"] is True
    assert result["strategy_used"] == recovery.SCROLL_INTO_VIEW
    assert recovery.KEYBOARD_ACTIVATE not in ctx.tried, "no further side effects once done"


def test_nothing_working_is_reported_as_nothing_working():
    ctx = _Ctx(succeeds_on="never")
    result = recovery.recover(ctx, has_bounds=True, can_confirm_focus=True)

    assert result["recovered"] is False
    assert result["verified"] is False
    assert result["final_error"] == "click_not_recovered_in_visible_window"
    assert len(ctx.tried) == 4


def test_an_offset_click_needs_something_to_aim_at():
    assert recovery.OFFSET_CLICK not in recovery.strategy_order(
        has_bounds=False, can_confirm_focus=True)


def test_without_a_way_to_check_focus_there_is_no_blind_enter():
    """A keypress into someone's browser is a side effect, not a retry."""
    assert recovery.KEYBOARD_ACTIVATE not in recovery.strategy_order(
        has_bounds=True, can_confirm_focus=False)


def test_a_strategy_that_raises_does_not_end_the_recovery():
    class _Explodes(_Ctx):
        def execute_step(self, step):
            self.tried.append(step)
            if step == recovery.SCROLL_INTO_VIEW:
                raise RuntimeError("window went away")
            return {"executed": True, "verified": step == recovery.OFFSET_CLICK,
                    "evidence": ["title_changed"]}

    ctx = _Explodes()
    result = recovery.recover(ctx, has_bounds=True, can_confirm_focus=True)
    assert result["strategy_used"] == recovery.OFFSET_CLICK


@pytest.mark.parametrize("error,recoverable", [
    ("no_effect", True), ("verification_failed", True), ("timeout", True),
    ("element_not_found", False), ("close_page_shortcut_forbidden", False),
])
def test_only_failures_worth_retrying_are_retried(error, recoverable):
    assert recovery.is_recoverable(error) is recoverable
