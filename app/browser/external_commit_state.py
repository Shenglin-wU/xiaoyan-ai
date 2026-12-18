# KEEP (stage-2 deep_deadcode_review): publish stage CLASSIFIER; complements the live
# completion_gate. Retained for high-risk-commit confirmation work; not on the formal
# path yet. See reports/deep_deadcode_review.md.
"""Generic multi-stage external-commit state machine (開發指令 §9).

A publish/submit on a modern SPA (Facebook, etc.) is NOT one click. It is a
sequence: open composer → fill editor → preflight (uploads / audience) → find the
real commit button → possible intermediate "下一步/繼續" steps → a possible
secondary confirmation → submitting (spinner) → verification → completed.

`classify_stage` re-derives the CURRENT stage from a structured signals dict
*after every tool execution* — it must NOT decide success from "the click caused
a DOM change". A dialog whose text changed may merely have advanced to the
audience/review step; a button renamed to 「發布」 still needs another press; a
spinner means publishing; a dialog disappearing is not proof of success.

Pure + offline-testable. No per-site selectors — the worker collects signals
generically (snapshot + outcome_verification JS) and this module reasons over them.
"""

from __future__ import annotations

from typing import Any

# Canonical stages (the brief's vocabulary).
DRAFT_READY = "draft_ready"
EDITOR_FILLED = "editor_filled"
PREFLIGHT = "preflight"
COMMIT_CANDIDATE_FOUND = "commit_candidate_found"
INTERMEDIATE_STEP = "intermediate_step"
SECONDARY_CONFIRMATION = "secondary_confirmation"
SUBMITTING = "submitting"
VERIFICATION = "verification"
COMPLETED = "completed"
RECOVERABLE_FAILURE = "recoverable_failure"
SWITCH_STRATEGY = "switch_strategy"
TERMINAL_FAILURE = "terminal_failure"

# Words on a button that ADVANCE the flow but are NOT the final commit. We must
# not collapse 「下一步/繼續」 into the same commit action as 「發布」 (§9).
INTERMEDIATE_WORDS = ("下一步", "繼續", "next", "continue", "下一頁", "前往")

# Errors that are worth recovering / switching strategy for, vs terminal.
_TERMINAL_ERRORS = ("login_required", "not_authenticated", "account_error",
                    "permission_denied", "authorization_invalid", "content_changed")


def _has_intermediate(actions: list[dict] | None) -> bool:
    for a in actions or []:
        name = (a.get("name") or a.get("text") or "").lower()
        if any(w.lower() in name for w in INTERMEDIATE_WORDS):
            return True
    return False


def _primary_commit(candidates: list[dict] | None) -> dict | None:
    best = None
    for c in candidates or []:
        if c.get("destructive"):
            continue
        if not c.get("visible", True) or not c.get("enabled", True):
            continue
        if best is None or c.get("confidence", 0) > best.get("confidence", 0):
            best = c
    if best and best.get("confidence", 0) >= 0.55:
        return best
    return None


# next_action per stage — what the agent should do next (never "final_response"
# while a publish is unverified, §13).
_NEXT_ACTION = {
    DRAFT_READY: "fill_editor",
    EDITOR_FILLED: "find_commit_action",
    PREFLIGHT: "wait_uploads",
    COMMIT_CANDIDATE_FOUND: "commit_action",
    INTERMEDIATE_STEP: "continue_intermediate_step",
    SECONDARY_CONFIRMATION: "handle_secondary_confirmation",
    SUBMITTING: "verify_publication",
    VERIFICATION: "verify_publication",
    COMPLETED: "done",
    RECOVERABLE_FAILURE: "recover_or_switch_strategy",
    SWITCH_STRATEGY: "recover_or_switch_strategy",
    TERMINAL_FAILURE: "report_failure_keep_content",
}


def classify_stage(signals: dict[str, Any]) -> dict[str, Any]:
    """Re-derive the current commit stage from structured signals.

    signals keys (all optional): content_present, editor_detected,
    commit_candidates(list), intermediate_actions(list), secondary_confirmation(bool),
    upload_in_progress(bool), submitting(bool), publication(dict from
    classify_publish_evidence), error(str), attempts_on_candidate(int),
    candidate_exhausted(bool).

    Returns {stage, next_action, reason, verified}.
    """
    s = signals or {}
    pub = s.get("publication") or {}

    def out(stage: str, reason: str, verified: bool = False) -> dict:
        return {"stage": stage, "next_action": _NEXT_ACTION.get(stage, "continue"),
                "reason": reason, "verified": verified}

    # 1) Real, verified publication wins over everything.
    if pub.get("verified"):
        return out(COMPLETED, "publication_verified", verified=True)

    # 2) Terminal errors (login lost / account / content changed) — keep content.
    err = (s.get("error") or "").lower()
    if any(t in err for t in _TERMINAL_ERRORS):
        return out(TERMINAL_FAILURE, f"terminal_error:{err}")

    # 3) Submitting in progress (spinner) — wait then verify; never claim success.
    if s.get("submitting") or s.get("spinner_present"):
        return out(SUBMITTING, "publish_in_progress")

    # 4) A secondary confirmation dialog (確定要公開發布嗎) is its own stage.
    if s.get("secondary_confirmation"):
        return out(SECONDARY_CONFIRMATION, "secondary_confirmation_dialog")

    # 5) Uploads/attachments still processing — stay in preflight.
    if s.get("upload_in_progress"):
        return out(PREFLIGHT, "upload_in_progress")

    # 6) The same candidate has been pressed twice with no progress → switch.
    if s.get("candidate_exhausted") or (s.get("attempts_on_candidate", 0) >= 2 and not pub.get("verified")):
        return out(SWITCH_STRATEGY, "candidate_exhausted_switch_strategy")

    # 7) A recoverable click error (overlay/intercept) → recover or switch.
    if err:
        return out(RECOVERABLE_FAILURE, f"recoverable_error:{err}")

    primary = _primary_commit(s.get("commit_candidates"))
    has_intermediate = _has_intermediate(s.get("intermediate_actions"))

    # 8) A real primary commit button is present and ready → commit.
    if primary:
        return out(COMMIT_CANDIDATE_FOUND, "primary_commit_button_ready")

    # 9) No commit button yet, but a 下一步/繼續 advance step exists → advance.
    if has_intermediate:
        return out(INTERMEDIATE_STEP, "intermediate_advance_step")

    # 10) Content is in the right editor but no commit button surfaced yet.
    if s.get("content_present") and s.get("editor_detected"):
        return out(EDITOR_FILLED, "content_in_editor_seeking_commit")
    if s.get("content_present"):
        return out(EDITOR_FILLED, "content_present")

    # 11) Nothing filled yet.
    return out(DRAFT_READY, "no_content_yet")


def build_commit_status(platform: str, signals: dict[str, Any],
                        authorization_valid: bool = False) -> dict[str, Any]:
    """The structured per-step status the brief (§7) wants logged for a publish
    task. Generic across platforms; `platform` is just a label."""
    s = signals or {}
    pub = s.get("publication") or {}
    stage = classify_stage(s)
    return {
        "platform": platform or "",
        "composer_open": bool(s.get("composer_open", s.get("editor_detected"))),
        "editor_detected": bool(s.get("editor_detected")),
        "content_present": bool(s.get("content_present")),
        "content_hash_match": bool(s.get("content_hash_match", s.get("content_present"))),
        "audience": s.get("audience") or "",
        "publish_button_candidates": s.get("commit_candidates") or [],
        "active_dialogs": s.get("active_dialogs") or [],
        "blocking_elements": s.get("blocking_elements") or [],
        "current_stage": stage["stage"],
        "next_action": stage["next_action"],
        "authorization_valid": bool(authorization_valid),
        "verified": stage["verified"],
        "publication_evidence": pub.get("evidence") or [],
    }
