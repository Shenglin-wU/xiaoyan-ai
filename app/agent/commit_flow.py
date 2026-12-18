"""Generic draft / commit pending-state machine (賈維斯化 通用化 §一/§五).

The same "OK" means different things depending on WHERE we are. This site-agnostic
state machine makes that explicit so a plain affirmative is never blindly treated as
"send it". It governs every high-risk commit (publish / send / submit / delete / pay /
order / signup / transfer / share), not just Facebook.

Pending states:
  none                          — nothing pending
  draft_preview                 — a draft is shown; OK = approve the DRAFT (not commit)
  draft_approved                — draft approved; ready to fill an editor
  editor_filled                 — text is verified in the editor; OK = confirm content,
                                  but a high-risk commit STILL needs its own confirmation
  commit_confirmation_required  — we asked "確定要送出嗎"; OK / 確定送出 = authorize commit
  commit_authorized             — user explicitly re-confirmed; the commit may run once

`interpret_reply` decides what an affirmative/negative reply means at the current
state; `next_state_after_fill` advances the state after a verified fill. Pure +
offline-testable; never decides safety on its own — it returns whether a commit is
authorized, the External Commit Gate enforces it.
"""

from __future__ import annotations

from typing import Any
from app.agent import pending_action

NONE = "none"
DRAFT_PREVIEW = "draft_preview"
DRAFT_APPROVED = "draft_approved"
EDITOR_FILLED = "editor_filled"
COMMIT_CONFIRMATION_REQUIRED = "commit_confirmation_required"
COMMIT_AUTHORIZED = "commit_authorized"

# Resolution semantics returned to the caller.
DRAFT_CONFIRMED = "draft_confirmed"
CONTENT_CONFIRMED_NEEDS_COMMIT_CONFIRM = "content_confirmed_needs_commit_confirmation"
COMMIT_NOW_AUTHORIZED = "commit_authorized"
HELD = "held"
NOT_RESOLVED = "not_resolved"

_HOLD = ("先不要", "不要發", "不要送", "別發", "別送", "先別", "取消", "等一下", "暫時不要",
         "先不要發", "先不要送", "不要publish", "不要")
_NEGATIVE = ("不行", "不可以", "不對", "再改", "改一下", "重寫", "重來", "不是這", "換一個")
# A STRONG, explicit commit affirmative ("確定送出 / 確定發布 / 送出吧 / 發吧").
_EXPLICIT_COMMIT = ("確定送出", "確定發布", "確定發佈", "確定傳送", "確定", "送出吧", "發吧",
                    "就發", "直接發", "送出", "傳送", "publish", "send it", "go")
_AFFIRMATIVE = ("ok", "好", "好的", "可以", "沒問題", "對", "嗯", "yes", "確認", "繼續", "行",
                "可以了", "就這樣", "沒錯")


def _norm(t: str) -> str:
    return (t or "").strip().lower()


def _is_hold(text: str) -> bool:
    t = text or ""
    return any(w in t for w in _HOLD) or any(w in t for w in _NEGATIVE)


def _is_affirmative(text: str) -> bool:
    """The whole reply is a yes. Never a prefix match.

    At the publish confirmation a prefix match authorized the commit on 「好想睡覺」
    (starts with 好) and on 「確定嗎」 (a question that starts with 確定). A reply is a
    yes only when it IS a yes word, or when the shared reader calls the whole reply
    a yes.
    """
    t = _norm(text).rstrip("。!！.~，, ")
    if not t or _is_hold(text) or pending_action.hesitates(text):
        return False
    if t in {_norm(w) for w in _AFFIRMATIVE + _EXPLICIT_COMMIT}:
        return True
    from app.agent import confirmation_resolver

    return confirmation_resolver.reply_kind(text) == confirmation_resolver.YES


def _is_explicit_commit(text: str) -> bool:
    """Only names the reason; matched whole so 「go」 is not found inside 「google」."""
    t = _norm(text).rstrip("。!！.~，, ")
    return t in {_norm(w) for w in _EXPLICIT_COMMIT}


def interpret_reply(pending_state: str, text: str) -> dict[str, Any]:
    """What does this reply mean at `pending_state`? Returns
    {semantic, commit_authorized, next_state, reason}."""
    state = pending_state or NONE

    def out(semantic: str, next_state: str, *, commit_authorized: bool = False,
            reason: str = "") -> dict[str, Any]:
        return {"semantic": semantic, "commit_authorized": commit_authorized,
                "next_state": next_state, "reason": reason}

    if state == NONE:
        return out(NOT_RESOLVED, NONE, reason="no_pending_state")

    if _is_hold(text):
        return out(HELD, NONE, reason="user_hold_or_negative")

    if not _is_affirmative(text):
        return out(NOT_RESOLVED, state, reason="reply_not_affirmative")

    if state == DRAFT_PREVIEW:
        # OK here approves the DRAFT only — never a commit.
        return out(DRAFT_CONFIRMED, DRAFT_APPROVED, reason="draft_approved_not_committed")

    if state == EDITOR_FILLED:
        # OK confirms the content, but a high-risk commit still needs its own ask.
        return out(CONTENT_CONFIRMED_NEEDS_COMMIT_CONFIRM, COMMIT_CONFIRMATION_REQUIRED,
                   reason="content_confirmed_still_need_commit_confirmation")

    if state == COMMIT_CONFIRMATION_REQUIRED:
        # Only here does an affirmative authorize the commit (explicit commit even more so).
        return out(COMMIT_NOW_AUTHORIZED, COMMIT_AUTHORIZED, commit_authorized=True,
                   reason=("explicit_commit_confirmed" if _is_explicit_commit(text)
                           else "commit_confirmed"))

    return out(NOT_RESOLVED, state, reason="unhandled_state")


def next_state_after_fill(*, verified: bool) -> str:
    """After a fill attempt: verified text in the editor advances to editor_filled;
    an unverified fill stays at draft_approved (never silently 'filled')."""
    return EDITOR_FILLED if verified else DRAFT_APPROVED
