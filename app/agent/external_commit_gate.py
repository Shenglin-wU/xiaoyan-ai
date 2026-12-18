"""Generic External Commit Gate (賈維斯化 通用化 §五/§七).

A single, site-agnostic gate for EVERY high-risk, hard-to-reverse commit:
publish / send (mail, LINE) / form-submit / delete / pay / order / signup / transfer /
share. It is NOT Facebook-specific and contains no selectors or coordinates.

The enforced flow (the brief):
  1. user asks to commit
  2. content not yet in the target editor   -> next_action = fill   (fill first)
  3. content filled but not re-confirmed     -> next_action = request_confirmation
                                                (ask using the site profile's wording)
  4. user explicitly re-confirmed            -> commit_authorized -> allow_commit
  5. low-risk action (e.g. a search)         -> no second confirmation needed

A plain "OK" never reaches allow_commit on its own — `commit_flow` must have advanced
the pending state to COMMIT_AUTHORIZED first. Pure + offline-testable.
"""

from __future__ import annotations

from typing import Any, Optional

from app.agent import commit_flow
from app.browser.site_profiles import GENERIC, SiteProfile

# Action kinds that require a filled editor before committing (compose-then-send).
_NEEDS_CONTENT = ("publish", "send", "submit", "post", "share", "comment")
# Action kinds that are high-risk but act on an existing target (no compose step).
_NO_CONTENT = ("delete", "pay", "order", "signup", "transfer", "purchase")

FILL = "fill"
REQUEST_CONFIRMATION = "request_confirmation"
COMMIT = "commit"
DONE_LOW_RISK = "commit_low_risk"
BLOCKED = "blocked"


def needs_content(action_type: str) -> bool:
    return (action_type or "") in _NEEDS_CONTENT


def evaluate(*, action_type: str, content_filled: bool, pending_state: str,
             commit_authorized: bool = False, content_required: Optional[bool] = None,
             profile: Optional[SiteProfile] = None) -> dict[str, Any]:
    """Decide the next step for a commit request. Returns
    {allow_commit, next_action, confirmation_question, reason, risk}."""
    p = profile or GENERIC
    at = action_type or p.commit_kind or "submit"
    if content_required is None:
        content_required = needs_content(at)

    def out(next_action: str, *, allow: bool = False, question: str = "",
            reason: str = "") -> dict[str, Any]:
        return {"allow_commit": allow, "next_action": next_action,
                "confirmation_question": question, "reason": reason,
                "risk": "low" if not p.requires_commit_confirmation else "high",
                "action_label": p.commit_action_label}

    # 2) content must be in the editor first.
    if content_required and not content_filled:
        return out(FILL, reason="content_not_filled_yet")

    # 5) low-risk action (e.g. search) — no second confirmation; commit once ready.
    if not p.requires_commit_confirmation:
        return out(DONE_LOW_RISK, allow=True, reason="low_risk_no_confirmation_needed")

    # 4) explicit re-confirmation already given.
    if commit_authorized or pending_state == commit_flow.COMMIT_AUTHORIZED:
        return out(COMMIT, allow=True, reason="commit_explicitly_authorized")

    # 3) filled but not re-confirmed -> ask, using the site profile's wording.
    return out(REQUEST_CONFIRMATION,
               question=p.commit_risk_phrase or "這個動作無法復原，確定要繼續嗎？",
               reason="awaiting_second_confirmation")
