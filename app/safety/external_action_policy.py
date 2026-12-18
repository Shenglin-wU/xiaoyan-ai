"""External Action Policy (開發指令 §2) — authorization for publish/send/upload.

Publishing, sending, uploading and public sharing are EXTERNAL side effects.
An explicit publish instruction ("幫我發文") binds a ONE-TIME authorization to
THIS reviewed content + platform + account + visibility. It is not re-used for
the next piece of content, and it is revoked by "先不要發".

Decided locally (never by the LLM). Site-agnostic. Explicit publish words are not
enough by themselves: the content must first be shown to the user and confirmed.
When platform/account/visibility are unclear, or the content is sensitive /
changed materially / the user said "先讓我看看", we still ask.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

DEFAULT_TTL_MINUTES = 30

# The owner said 「先不要發布」 / 「只產生草稿，不要發布」: kept in the conversation's Task State
# until the owner explicitly says to publish. A later 「好」/「OK」 approves the DRAFT only
# (installed log 2026-12-03 review: 「好」 after a hold filled the composer and pressed
# 發佈). Read at every entry that could press a publish button.
HOLD_FIELD = "publish_hold"


def owner_forbade_publishing(task_id: Optional[str] = None) -> bool:
    """True while the owner's 「不要發布」 stands for this conversation (default: the task
    this thread drives). Unreadable state is no hold here: every press still needs its own
    authorization, which a hold never gives."""
    try:
        if not task_id:
            from app.agent import cancellation

            task_id = cancellation.mine()
        if not task_id:
            return False
        from app.db import database

        return bool((database.get_task_state(str(task_id)) or {}).get(HOLD_FIELD))
    except Exception:  # noqa: BLE001
        return False


def content_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def make_authorization(*, platform: str, account: str, content: str, visibility: str,
                       now: Optional[datetime] = None, ttl_minutes: int = DEFAULT_TTL_MINUTES,
                       source_text: str = "") -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    return {
        "action": "publish",
        "platform": platform or "",
        "account": account or "",
        "content_hash": content_hash(content),
        "visibility": visibility or "default",
        "source_text": source_text,
        "issued_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=ttl_minutes)).isoformat(),
        "single_use": True,
        "used": False,
    }


def is_valid(auth: Optional[dict], *, content: str, now: Optional[datetime] = None) -> bool:
    """A one-time authorization is valid only for the SAME content, unexpired,
    unused. Different content (a new article) → invalid → must re-authorize."""
    if not auth or auth.get("used"):
        return False
    if auth.get("content_hash") != content_hash(content):
        return False
    now = now or datetime.now(timezone.utc)
    try:
        if datetime.fromisoformat(auth["expires_at"]) < now:
            return False
    except Exception:  # noqa: BLE001
        return False
    return True


# Conditions that force a confirmation even if the user said "publish" (§2.3).
#
# 使用者明確指示「發文」仍不是最後送出的充分條件。正式測試版要求先顯示完整內容，
# 由使用者確認同一份內容後才授權一次性外部送出。當 explicit 時，帳號/能見度仍可
# 使用目前平台預設，但平台、多帳號、多平台、內容變更、敏感內容都會再次確認。
def _ambiguity_reasons(ctx: dict, *, explicit: bool = False) -> list[str]:
    reasons = []
    if not ctx.get("platform"):
        reasons.append("platform_unclear")        # 不知道發去哪 → 一定要問
    if ctx.get("multiple_accounts"):
        reasons.append("multiple_accounts")        # 有多個帳號可選 → 真會發錯
    if ctx.get("multi_platform"):
        reasons.append("multiple_platforms")       # 多平台 → 真會發錯
    if ctx.get("content_changed"):
        reasons.append("content_changed_after_compose")  # 內容在核可後又變了 → 完整性
    if ctx.get("sensitive"):
        reasons.append("sensitive_content")
    if ctx.get("money_or_legal"):
        reasons.append("money_or_legal_statement")
    if ctx.get("user_wants_preview"):
        reasons.append("user_asked_to_preview")
    if not explicit:
        # 沒有明確發布字眼時,連『沒指定帳號/能見度』也要先問(保守)。
        if not ctx.get("account"):
            reasons.append("account_unclear")
        if not ctx.get("visibility"):
            reasons.append("visibility_unclear")
    return reasons


def evaluate(understanding: dict, publish_context: Optional[dict] = None,
             *, now: Optional[datetime] = None) -> dict[str, Any]:
    """Return {authorized, needs_confirmation, reason, authorization}.

    authorized=True with an authorization dict means the final submit may proceed
    without re-asking. needs_confirmation=True means ask exactly one clear
    question before publishing.
    """
    ctx = publish_context or {}
    pa = (understanding or {}).get("publish_authorization") or {}
    level = (understanding or {}).get("content_task_level")

    # Cancel/hold: revoke any pending publish; nothing to authorize. A hold the owner
    # gave on an earlier turn stands until they explicitly say to publish.
    if pa.get("revoke") or level == "cancel_publish" or (understanding or {}).get(HOLD_FIELD):
        return {"authorized": False, "needs_confirmation": False,
                "reason": "publish_revoked", "authorization": None}

    # Not a publish/schedule task → no external authorization needed here.
    if level not in ("publish_content", "schedule_content"):
        return {"authorized": False, "needs_confirmation": False,
                "reason": "not_a_publish_task", "authorization": None}

    # No explicit publish words → must confirm before any external submit.
    if not pa.get("explicit"):
        return {"authorized": False, "needs_confirmation": True,
                "reason": "no_explicit_publish_authorization", "authorization": None}

    if not ctx.get("content_preview_confirmed"):
        return {"authorized": False, "needs_confirmation": True,
                "reason": "content_preview_required", "authorization": None}

    reasons = _ambiguity_reasons(ctx, explicit=True)   # explicit publish words → default the routine bits
    if reasons:
        return {"authorized": False, "needs_confirmation": True,
                "reason": reasons[0], "ambiguities": reasons, "authorization": None}

    auth = make_authorization(
        platform=ctx.get("platform", ""), account=ctx.get("account", ""),
        content=ctx.get("content", ""), visibility=ctx.get("visibility", "default"),
        now=now, source_text=pa.get("source_text", ""))
    return {"authorized": True, "needs_confirmation": False,
            "reason": "explicit_one_time_authorization", "authorization": auth}


def secondary_confirmation_decision(auth: Optional[dict], secondary: dict) -> dict[str, Any]:
    """When the platform shows a 2nd confirmation after pressing publish (§6).

    If nothing material changed (same content/account/visibility) and a valid
    one-time authorization exists, the agent may complete the confirmation. If
    the 2nd screen introduces a NEW significant option (e.g. choose a new
    visibility), it must ask the user.
    """
    # Not knowing what the second screen asks is not the same as knowing it asks
    # nothing. Nothing produced these two keys until the dialog reader was taught to
    # report the controls it finds, so this function would have said 「proceed」 to a
    # screen carrying a visibility selector - the one case it exists to catch.
    if not secondary.get("options_inspected"):
        return {"may_proceed": False, "needs_confirmation": True,
                "reason": "secondary_screen_not_inspected"}
    new_options = secondary.get("new_significant_options") or []
    visibility_changed = secondary.get("visibility_choice_required")
    if visibility_changed or new_options:
        return {"may_proceed": False, "needs_confirmation": True,
                "reason": "secondary_screen_adds_significant_option"}
    if not auth:
        return {"may_proceed": False, "needs_confirmation": True,
                "reason": "no_authorization_for_secondary"}
    return {"may_proceed": True, "needs_confirmation": False,
            "reason": "within_original_authorization"}
