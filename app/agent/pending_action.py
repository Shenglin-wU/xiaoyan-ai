"""Durable Pending Action (任務-FB §二) — the structured "what 小言 is waiting to do
next" that survives across conversation turns.

The concrete break this fixes: the user says 「先擬稿，我看過 OK 再發」, 小言 shows the
draft, then the turn ends and NOTHING durable records that a publish is queued
behind a review. The next turn's plain 「OK」 therefore looks like fresh chat. A
pending action makes the queued publish a first-class, persisted object bound to
THIS draft, so a contextual 「OK」 resolves to authorizing the SAME content.

Pure functions over dicts (DB I/O lives in app.db.database via task_state). No
per-site logic; the platform is just a string the executor later acts on.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

# Affirmatives that, in the context of a draft-awaiting-approval, mean "yes, do the
# queued action" (任務-FB §二). Kept deliberately small + explicit so a generic
# chat sentence does not accidentally trigger a publish.
DEFAULT_CONFIRMATION = ["OK", "ok", "好", "好的", "可以", "可以了", "沒問題",
                        "就這樣", "發吧", "發布", "發出去", "送出", "可以發"]

# A yes that keeps talking is not a yes. 「好 我再想想」 authorized a Facebook
# publish, because the check accepted any message STARTING with an affirmative. For
# an irreversible outside-world action the approval has to be the whole message -
# hesitating, weighing it up, or adding a condition all mean not yet.
HESITATION = ("再想想", "再看看", "再說", "考慮", "等我", "想一下", "看一下",
              "不過", "但是", "可是", "先看", "稍後", "我想", "不確定",
              "或者", "要不要改", "改一下", "修一下")


def hesitates(text: str) -> bool:
    """Does this reply weigh the decision rather than make it?"""
    return any(word in (text or "") for word in HESITATION)


# How long a queued publish stays valid for a one-word approval (minutes). After
# this the user must restate the intent — we never silently publish a stale draft.
DEFAULT_TTL_MINUTES = 60

PUBLISH = "publish_content"


def content_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def make_publish_pending(*, draft_id: str, content: str, target_platform: str = "",
                         account: str = "", visibility: str = "",
                         expected_confirmation: Optional[list[str]] = None,
                         now: Optional[datetime] = None,
                         ttl_minutes: int = DEFAULT_TTL_MINUTES) -> dict[str, Any]:
    """Build a durable pending publish action bound to THIS draft's content hash."""
    now = now or datetime.now(timezone.utc)
    return {
        "type": PUBLISH,
        "draft_id": draft_id or uuid.uuid4().hex,
        "content_hash": content_hash(content),
        "target_platform": target_platform or "",
        "account": account or "",
        "visibility": visibility or "",
        "expected_confirmation": list(expected_confirmation or DEFAULT_CONFIRMATION),
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=ttl_minutes)).isoformat(),
        "consumed": False,
    }


def is_expired(pending: Optional[dict], *, now: Optional[datetime] = None) -> bool:
    if not pending:
        return True
    now = now or datetime.now(timezone.utc)
    try:
        return datetime.fromisoformat(pending["expires_at"]) < now
    except Exception:  # noqa: BLE001
        return True


def matches_content(pending: Optional[dict], content: str) -> bool:
    """True only when `content` is the SAME draft the pending action was created
    for. A materially changed draft invalidates the queued approval (§六)."""
    if not pending:
        return False
    return pending.get("content_hash") == content_hash(content)


def is_active(pending: Optional[dict], *, now: Optional[datetime] = None) -> bool:
    return bool(pending) and not pending.get("consumed") and not is_expired(pending, now=now)
