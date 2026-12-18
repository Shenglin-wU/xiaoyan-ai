"""Live-commit consent (通用化 §八/§九) — the gate between a DRY RUN and a real,
irreversible external commit.

Two phases:
  - Dry Run (default): 小言 drafts, fills the editor, verifies the text, locates the
    commit button, and STOPS — it never actually clicks publish/send/submit.
  - Live Commit: only after the user gives EXPLICIT consent to perform real external
    actions. Consent can be a one-off phrase in the message, or a stored standing
    setting the user turned on knowingly.

This is ON TOP of the per-task commit_confirmation (commit_flow): the user still has
to confirm the specific action; this gate additionally governs whether 小言 is allowed
to perform real external commits at all. Per the project rules, 小言 must never
self-publish without this explicit human consent.
"""

from __future__ import annotations

# Explicit one-off consent phrases for performing a REAL external commit.
_EXPLICIT = ("我同意測試真實發布", "同意測試真實發布", "同意真實發布", "我同意真實發布",
             "我同意實際發布", "同意實際送出", "我授權實際送出", "我同意真的發送",
             "可以真的發布", "可以實際發布", "i consent to real publishing")
# A softer combo: an agreement to publish + an explicit "content may be public".
_AGREE = ("同意", "授權", "可以", "consent", "agree")
_PUBLIC_OK = ("內容可以公開", "可以公開", "公開沒問題", "content can be public",
              "content may be public", "ok to be public")

SETTING_KEY = "live_commit_enabled"


def is_explicit_live_consent(text: str) -> bool:
    """True when THIS message explicitly authorizes a real external commit."""
    t = text or ""
    if any(p in t for p in _EXPLICIT):
        return True
    low = t.lower()
    has_public = any((w in t) or (w.lower() in low) for w in _PUBLIC_OK)
    has_agree = any((w in t) or (w.lower() in low) for w in _AGREE)
    return bool(has_public and has_agree)


def is_live_commit_authorized(*, message: str = "", stored_setting: bool = False) -> bool:
    """Live commit is allowed if the user has a standing opt-in setting OR gave
    explicit consent in this message. Otherwise we stay in Dry Run."""
    return bool(stored_setting) or is_explicit_live_consent(message)
