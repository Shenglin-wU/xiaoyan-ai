"""Browser state detector (通用 Agent 核心 §五) — generically decide what STATE the page
is in, so the brain knows whether it may type / click / paste / commit right now. Used as
the acceptance for Facebook Photo Viewer / Chrome permission prompts, but it is NOT a
per-site patch: it reasons over the observed elements + url/title.

States: editor_focused / composer_open / photo_viewer / permission_prompt / login /
captcha / search_box_focused / feed / unknown. Each maps to can_type / can_paste /
can_click / can_commit so an action is refused when the state is wrong.
"""

from __future__ import annotations

from typing import Any

EDITOR_FOCUSED = "editor_focused"
COMPOSER_OPEN = "composer_open"
PHOTO_VIEWER = "photo_viewer"
PERMISSION_PROMPT = "permission_prompt"
LOGIN = "login"
CAPTCHA = "captcha"
SEARCH_BOX = "search_box_focused"
FEED = "feed"
UNKNOWN = "unknown"

_VIEWER_WORDS = ("離開相片", "相片檢視", "photo viewer", "上一張", "下一張", "/photo/",
                 "previous photo", "next photo", "關閉相片")
_SEARCH_WORDS = ("搜尋", "search")


def _labels(obs: dict) -> list[str]:
    out = []
    for e in obs.get("elements") or []:
        out.append(e.get("label") or e.get("name") or e.get("text") or "")
    return out


def _any(strings, words) -> bool:
    for s in strings:
        low = (s or "").lower()
        if any((w in (s or "")) or (w.lower() in low) for w in words):
            return True
    return False


def classify(obs: dict) -> dict[str, Any]:
    """obs: {elements, url, title, composer_dialog_visible?, editor_focused?,
    selected_text_length?}. Returns {state, can_type, can_paste, can_click, can_commit,
    reason}."""
    obs = obs or {}
    labels = _labels(obs)
    url = (obs.get("url") or "").lower()
    title = (obs.get("title") or "")

    def out(state, *, type_=False, paste=False, click=True, commit=False, reason=""):
        return {"state": state, "can_type": type_, "can_paste": paste,
                "can_click": click, "can_commit": commit, "reason": reason}

    # high-risk gates first.
    from app.agent import session_readiness as sr
    blk = sr.detect_page_blockers([{"label": s} for s in labels])
    if blk["captcha_detected"]:
        return out(CAPTCHA, click=False, reason="captcha")
    if blk["two_factor_required"] or blk["login_required"]:
        return out(LOGIN, click=False, reason="login_required")
    from app.browser import browser_prompt_classifier as bpc
    if bpc.classify([{"label": s} for s in labels])["present"]:
        return out(PERMISSION_PROMPT, click=True, reason="browser_permission_prompt")

    if "/photo/" in url or _any(labels, _VIEWER_WORDS):
        return out(PHOTO_VIEWER, click=True, reason="photo_viewer_open")

    if obs.get("editor_focused") or obs.get("composer_dialog_visible"):
        # an editor is open/focused → typing & pasting are allowed.
        return out(EDITOR_FOCUSED if obs.get("editor_focused") else COMPOSER_OPEN,
                   type_=True, paste=True, click=True, commit=True, reason="editor_ready")

    # a focused search box is editable but pasting a draft there is wrong.
    if obs.get("focused_role") in ("searchbox",) or (
            obs.get("focused_label") and _any([obs.get("focused_label")], _SEARCH_WORDS)):
        return out(SEARCH_BOX, type_=False, paste=False, click=True, reason="focus_on_search")

    if labels:
        return out(FEED, type_=False, paste=False, click=True, reason="on_feed_no_editor")
    return out(UNKNOWN, type_=False, paste=False, click=True, reason="state_unknown")


def can_paste(obs: dict) -> bool:
    return bool(classify(obs)["can_paste"])
