"""Tab reuse safety policy (開發指令 §七).

Decides whether an existing matching tab may be SAFELY reused, or whether 小言
must open a fresh task tab instead. When unsure, never overwrite — open new.

Pure + offline-testable.
"""

from __future__ import annotations

from typing import Any

# A tab in one of these states must NOT be reused / navigated over.
_SENSITIVE_URL_MARKERS = ("/checkout", "/payment", "/pay", "/bank", "atm", "/transfer",
                          "/login", "/signin", "accounts.", "/oauth", "/billing")
_SENSITIVE_TITLE_MARKERS = ("付款", "結帳", "轉帳", "銀行", "登入中", "信用卡", "checkout", "payment")


def can_reuse(tab: dict[str, Any], *, user_requested_new: bool = False,
              allow_playing: bool = False, task_type: str = "") -> dict[str, Any]:
    """Return {reuse, reason}. Conservative: any doubt -> do not reuse.

    allow_playing=True (a SAME-platform media task, e.g. play another YouTube song)
    means a playing tab is the RIGHT tab to reuse — interrupting our own media tab to
    play the next song is expected, not an unauthorized interruption (通用 §三)."""
    if user_requested_new:
        return {"reuse": False, "reason": "user_requested_new_tab"}
    role = tab.get("role")
    if role == "control":
        return {"reuse": False, "reason": "control_tab_protected"}
    if tab.get("protected"):
        return {"reuse": False, "reason": "tab_protected"}
    if (tab.get("playing_important") or tab.get("media_playing")) and not allow_playing:
        return {"reuse": False, "reason": "playing_content_unauthorized_interrupt"}
    if tab.get("has_unsubmitted_form") or tab.get("has_draft"):
        return {"reuse": False, "reason": "unsubmitted_form_or_draft"}
    if tab.get("busy_other_task"):
        return {"reuse": False, "reason": "occupied_by_another_task"}
    url = (tab.get("url") or "").lower()
    title = (tab.get("title") or "").lower()
    if any(m in url for m in _SENSITIVE_URL_MARKERS) or any(m in title for m in _SENSITIVE_TITLE_MARKERS):
        return {"reuse": False, "reason": "sensitive_page"}
    try:
        from app.browser import task_surface
        surface = task_surface.classify(url, task_type=task_type)
        if not surface.get("ok"):
            return {"reuse": False, "reason": surface.get("reason", "wrong_task_surface")}
    except Exception:  # noqa: BLE001
        pass
    # a user tab is reusable for the SAME site only if none of the above tripped
    return {"reuse": True, "reason": "safe_to_reuse"}


def decide(tabs: list[dict[str, Any]], target_url: str, *, task_type: str = "",
           user_requested_new: bool = False) -> dict[str, Any]:
    """Combine match + safety: returns {action: reuse|open_new, tab?, reason}."""
    from app.browser import tab_matcher

    if user_requested_new:
        return {"action": "open_new", "reason": "user_requested_new_tab"}
    best = tab_matcher.best_match(tabs, target_url, task_type=task_type)
    if best is None:
        return {"action": "open_new", "reason": "no_matching_tab"}
    # A same-platform media task may reuse its own playing tab (play the next song in it).
    allow_playing = task_type == "media"
    safe = can_reuse(best, user_requested_new=user_requested_new,
                     allow_playing=allow_playing, task_type=task_type)
    if safe["reuse"]:
        return {"action": "reuse", "tab": best, "reason": "matched_and_safe",
                "match_score": best.get("match_score")}
    return {"action": "open_new", "reason": f"matched_but_unsafe:{safe['reason']}"}
