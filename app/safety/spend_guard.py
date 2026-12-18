"""No AI picture or video is made on the owner's money unless the owner asked for it.

Phase 0 (owner, 2026-11-15: 「Never incur paid media-generation costs without
authorization」). A booked Instagram post with no picture told the scheduled run 「先依內容
做一張圖再發」: at the post's time, with nobody at the computer, the image model was
called on a paid key and the picture went out unseen.

The rule: a scheduled run (a routine the scheduler started) never draws or films with
AI - paid or free. It uses the media the owner gave, or reports what is missing. A turn
the owner is having still draws when the owner asks (that IS the authorization, as
before). A standing budget for unattended generation does not exist yet; it would be
the owner's to set (Phase 1).
"""

from __future__ import annotations

REFUSED = "media_generation_not_authorized"
MESSAGE = ("排程自動執行時，小言不會自己用 AI 做圖或做影片（可能產生費用，也沒有經過你同意）。"
           "請用你提供的圖片或影片；缺素材的話我會告訴你缺什麼。")


def generation_allowed() -> bool:
    """May AI media be generated in this turn? Not in a scheduled (unattended) run."""
    try:
        from app.runtime import proactive

        return not proactive.executing_routine()
    except Exception:  # noqa: BLE001 - unknown: the owner's own turn, as before
        return True


def refusal() -> dict:
    return {"ok": False, "error": REFUSED, "message": MESSAGE}
