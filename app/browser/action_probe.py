"""Safe action probe (本輪 §五) — like JARVIS, 小言 may TRY low-risk actions to find
the right UI (open the composer, focus the box, Tab, Esc, copy/paste), but NEVER a
committing action (publish / delete / pay / submit / share / invite / confirm).

Pure safety decisions + bounded budgets here; the actual key/click is done by the
caller (input_controller / keyboard) so this stays testable.
"""

from __future__ import annotations

from typing import Any

from app.browser import candidate_classifier as cc

ALLOWED = ("click_composer_trigger", "focus_editable", "tab_next",
           "select_all", "copy", "paste_draft")
FORBIDDEN = ("publish", "delete", "pay", "submit", "share", "invite", "confirm_high_risk")

BUDGET = {"max_probe_attempts": 5, "max_same_page_observations": 2, "max_focus_steps": 40}


def is_probe_allowed(action: str) -> bool:
    return action in ALLOWED and action not in FORBIDDEN


def can_probe_candidate(candidate: dict) -> bool:
    """A candidate may be probed only if it is NOT a publish/high-risk control."""
    c = candidate or {}
    if c.get("semantic_type") == cc.COMMIT_ACTION:
        return False
    if c.get("risk") == "high":
        return False
    return bool(c.get("probe_allowed"))


def verify_probe_effect(before: dict, after: dict) -> dict[str, Any]:
    """Did a probe click do something useful? {effective, signals}. A useful effect:
    a composer dialog appeared, an editable area appeared, or the active element
    became editable. No change => ineffective => try the next candidate."""
    signals = []
    if after.get("composer_dialog_visible") and not before.get("composer_dialog_visible"):
        signals.append("composer_dialog_appeared")
    if after.get("editable_present") and not before.get("editable_present"):
        signals.append("editable_area_appeared")
    if after.get("active_editable") and not before.get("active_editable"):
        signals.append("active_element_editable")
    if after.get("title") and after.get("title") != before.get("title"):
        signals.append("page_changed")
    return {"effective": bool(signals), "signals": signals}


def next_probe_target(classified: list[dict], attempted: set) -> dict | None:
    """Pick the next safe candidate to probe (composer_trigger first), skipping ones
    already tried and anything not probe-allowed."""
    for c in classified:
        cid = c.get("candidate_id")
        if cid in attempted:
            continue
        if can_probe_candidate(c) and c.get("semantic_type") in (cc.COMPOSER_TRIGGER, cc.EDITABLE_AREA):
            return c
    return None


def should_stop(state: dict) -> tuple[bool, str]:
    """Bounded by the §五 budgets. state: {probe_attempts, same_page_observations,
    focus_steps}. Returns (stop, reason)."""
    s = state or {}
    if s.get("probe_attempts", 0) >= BUDGET["max_probe_attempts"]:
        return True, "max_probe_attempts"
    if s.get("same_page_observations", 0) >= BUDGET["max_same_page_observations"]:
        return True, "max_same_page_observations"
    if s.get("focus_steps", 0) >= BUDGET["max_focus_steps"]:
        return True, "max_focus_steps"
    return False, ""
