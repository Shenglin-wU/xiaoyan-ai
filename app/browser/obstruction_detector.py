"""Generic popup / overlay / obstruction handler (通用 Web Agent §三).

Before continuing a web task, detect things that block the page — cookie banners,
announcements, consent dialogs, generic overlays — and decide a SAFE next action.
Site-agnostic: classification is by generic label keywords over observed candidates,
never a per-site selector.

Two outcomes:
  - auto_closable: a low-risk dismiss (close / 我知道了 / 接受必要 cookie / skip). 小言
    may press it itself to clear the obstruction, then resume the task.
  - needs_user_attention: a high-risk gate that must NOT be auto-clicked — login,
    CAPTCHA, 2FA, a legal high-risk consent, a delete/publish confirmation, permission
    request. 小言 stops and reports honestly.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.agent import session_readiness as sr

# Obstruction types.
COOKIE_CONSENT = "cookie_consent"
ANNOUNCEMENT = "announcement"
OVERLAY = "overlay"
MODAL_POPUP = "modal_popup"
PRIVACY_CONSENT = "privacy_consent"
LEGAL_HIGH_RISK = "legal_high_risk_consent"
DELETE_CONFIRMATION = "delete_confirmation"
PUBLISH_CONFIRMATION = "publish_confirmation"
PERMISSION_REQUEST = "permission_request"

# Safe dismiss labels (low-risk: acknowledge / accept necessary cookies / skip).
#
# Do NOT include generic "關閉 / close / X" here. On social feeds those labels often
# belong to normal content cards or browser/tab chrome, not a blocking overlay. Closing
# them is exactly the class of bug where 小言 "關掉網頁/貼文" while trying to proceed.
_SAFE_DISMISS = ("我知道了", "我瞭解", "我了解", "知道了", "略過", "跳過", "稍後",
                 "下次再說", "確定", "好", "ok", "got it", "skip",
                 "later", "no thanks", "繼續使用", "開始使用", "接受必要", "只接受必要",
                 "接受全部", "全部接受", "同意並繼續", "accept all", "accept", "i agree",
                 "agree", "同意使用", "我同意")
_COOKIE_WORDS = ("cookie", "cookies", "隱私權", "隱私政策", "使用條款", "我們使用",
                 "本網站使用")
_COOKIE_STRONG = ("cookie", "cookies", "我們使用", "本網站使用")
_CONSENT_BUTTON = ("接受", "同意", "accept", "agree", "允許", "我知道了", "好的", "ok", "got it")
_ANNOUNCE_WORDS = ("公告", "announcement", "最新消息", "系統訊息", "注意事項",
                   "維護", "服務條款更新")
_PRIVACY_WORDS = ("個資", "個人資料", "蒐集", "隱私同意", "資料使用同意")
# High-risk consents — never auto-click these (they commit something irreversible).
_LEGAL_HIGH_RISK = ("法律聲明", "免責聲明同意", "我已詳閱並同意", "我已閱讀並同意", "承擔法律",
                    "法律責任", "切結", "授權書", "授權同意書")
_DELETE_WORDS = ("確定刪除", "刪除嗎", "永久刪除", "delete this", "confirm delete")
_PUBLISH_WORDS = ("確定發布", "確定發佈", "確定公開", "公開發布嗎", "確定送出嗎")
_SAFE_DISMISS_TEXT = (
    "知道了", "稍後再說", "不用了", "略過", "我知道了",
    "同意", "不同意", "接受", "接受全部", "僅必要", "ok", "got it", "skip",
    "later", "no thanks", "accept", "agree",
)
_MODAL_WORDS = (
    "訂閱", "電子報", "客服", "小秘書", "優惠", "活動", "廣告", "立即了解",
    "newsletter", "subscribe", "promotion", "campaign", "popup", "modal",
)

# 必須是『權限請求』的具體片語 — 裸的「麥克風」「相機」「允許使用」會用 substring 命中網站正常 UI
# （FB 首頁的直播/視訊/拍照按鈕標籤含 相機/麥克風 → 被誤判成『頁面要求授權』而停下，使用者實測「打開FB」）。
# 真正的權限請求會說「使用你的麥克風 / 允許存取你的位置」等完整片語；Chrome 自身的權限氣泡另由
# browser_chrome_obstruction_detector 先處理（本清單只管網站內嵌的權限請求）。
_PERMISSION_WORDS = ("允許存取你的", "允許使用你的", "要求存取你的", "位置存取權", "通知權限",
                     "使用你的麥克風", "使用你的相機", "存取你的麥克風", "存取你的相機",
                     "allow location", "allow notifications", "allow microphone",
                     "allow camera", "use your location", "use your microphone",
                     "use your camera")


def _label(e: dict) -> str:
    return (e.get("label") or e.get("name") or e.get("text") or "")


def _any(elements: list[dict], words) -> bool:
    for e in elements or []:
        s = _label(e)
        low = s.lower()
        if any((w in s) or (w.lower() in low) for w in words):
            return True
    return False


def _find_dismiss(elements: list[dict]) -> Optional[dict]:
    """Pick a low-risk dismiss control to clear an obstruction."""
    for e in elements or []:
        s = _label(e).strip()
        low = s.lower()
        role = (e.get("role") or "").lower()
        if role and role not in ("button", "link", "menuitem", ""):
            continue
        if any(s == w or low == w.lower() for w in _SAFE_DISMISS + _SAFE_DISMISS_TEXT) \
                or (len(s) <= 24 and any(_word_in(w, s) for w in _SAFE_DISMISS + _SAFE_DISMISS_TEXT)):
            return e
    return None


def _word_in(word: str, label: str) -> bool:
    """A dismiss word inside a short button label (「我知道了！」「Accept all cookies」).
    A short word is only ever the whole label: 「ok」 is inside 「Facebook」 and 「好」
    inside 「好友」, and the logged-in feed's Facebook link was picked as the button that
    closes a banner (owner's test, 2026-11-03)."""
    w, low = word.lower(), label.lower()
    if w.isascii():
        return len(w) >= 4 and re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", low) is not None
    return len(w) >= 2 and w in label


_CLOSE_WORDS = ("關閉", "close", "x", "×", "✕", "✖")


def _has_close(elements: list[dict]) -> bool:
    """A button whose whole label is a close mark: a notice that can be closed (never
    pressed on the owner's behalf - see _SAFE_DISMISS)."""
    return any(str(e.get("role") or "").lower() in ("button", "") and _label(e).strip().lower() in _CLOSE_WORDS
               for e in elements or [])


def _looks_like_modal(elements: list[dict]) -> bool:
    for e in elements or []:
        role = (e.get("role") or "").lower()
        label = _label(e)
        low = label.lower()
        if role in ("dialog", "alertdialog", "modal"):
            return True
        if e.get("modal") is True or e.get("aria_modal") is True:
            return True
        if any((w in label) or (w.lower() in low) for w in _MODAL_WORDS):
            return True
    return False


def _find_modal_close(elements: list[dict]) -> Optional[dict]:
    if not _looks_like_modal(elements):
        return None
    close_words = ("關閉", "close", "x", "×", "✕", "✖")
    for e in elements or []:
        s = _label(e).strip()
        low = s.lower()
        role = (e.get("role") or "").lower()
        if role and role not in ("button", "link", "menuitem", ""):
            continue
        if not e.get("clickable_point"):
            continue
        if any(s == w or low == w.lower() for w in close_words):
            return e
    return None


def detect(elements: list[dict], *, task_needs_location: bool = False,
           task_is_download: bool = False) -> dict[str, Any]:
    """Return {present, obstructions, blocking, needs_user_attention, reason,
    dismiss_target, scope?, obstruction_type?, action_taken?}. `blocking` means the
    task can't continue until handled."""
    els = elements or []
    # 0) BROWSER-CHROME prompts (Chrome/Edge permission bubbles) are handled before
    # in-page popups (通用 Web Agent §三): a notification/location prompt is auto-blocked
    # so the task resumes; camera/mic/download/unknown need the user.
    from app.browser import browser_chrome_obstruction_detector as bcod
    bc = bcod.detect(els, task_needs_location=task_needs_location,
                     task_is_download=task_is_download)
    if bc.get("present"):
        if bc.get("requires_user_attention") or not bc.get("action_button"):
            return {"present": True, "obstructions": [bc["obstruction_type"]],
                    "blocking": True, "needs_user_attention": True,
                    "reason": bc["obstruction_type"], "dismiss_target": None,
                    "scope": "browser_chrome", "obstruction_type": bc["obstruction_type"]}
        return {"present": True, "obstructions": [bc["obstruction_type"]],
                "blocking": True, "needs_user_attention": False, "reason": "",
                "dismiss_target": bc["action_button"], "scope": "browser_chrome",
                "obstruction_type": bc["obstruction_type"], "action_taken": bc["action_taken"]}

    # 1) High-risk gates that require the user — never auto-handle.
    blockers = sr.detect_page_blockers(els)
    if blockers["two_factor_required"]:
        return _attn(sr.TWO_FACTOR_REQUIRED)
    if blockers["captcha_detected"]:
        return _attn(sr.CAPTCHA_DETECTED)
    if blockers["login_required"]:
        return _attn(sr.LOGIN_REQUIRED)
    if _any(els, _LEGAL_HIGH_RISK):
        return _attn("legal_high_risk_consent", otype=LEGAL_HIGH_RISK)
    if _any(els, _PERMISSION_WORDS):
        return _attn("user_permission_required", otype=PERMISSION_REQUEST)
    if _any(els, _DELETE_WORDS):
        return _attn("delete_confirmation", otype=DELETE_CONFIRMATION)
    if _any(els, _PUBLISH_WORDS):
        return _attn("publish_confirmation", otype=PUBLISH_CONFIRMATION)

    # 2) Low-risk obstructions we can safely dismiss to resume the task.
    obstructions = []
    # A banner asks: its words sit on text or buttons, not on a footer's links to the
    # policy pages. 「Cookie 使用政策」「隱私政策」 as links under X's sign-in page read as
    # a cookie banner, and the link was chosen as the button to dismiss it (2026-10-19).
    # A footer's own list item (「Cookie」 beside 「隱私政策」 on Facebook's logged-in
    # feed) is not a banner either, and a banner says it in a sentence: a bare
    # 「Cookie」 / 「Cookies 設定」 is a menu or footer entry (owner's test, 2026-11-03).
    banner = [e for e in els if str(e.get("role") or "").lower() not in ("link", "listitem")]
    sentences = [e for e in banner if len(_label(e).strip()) >= 12]
    # 隱私權 / 使用條款 are in every footer (Instagram's 「使用條款·」 list item): on their
    # own they are a banner only beside a button that accepts or agrees.
    if _any(sentences, _COOKIE_STRONG) or (_any(banner, _COOKIE_WORDS) and _any(
            [e for e in els if str(e.get("role") or "").lower() == "button"], _CONSENT_BUTTON)):
        obstructions.append(COOKIE_CONSENT)
    # An announcement is in the way only when it is one: a dialog, or a notice with its own
    # button to acknowledge it. 「公告」 in an ordinary list row (「耶誕節活動公告（草稿）」) or a
    # page's heading is content - read as an overlay with nothing to dismiss, it stopped every
    # task on the page (vision-to-action milestone, 2026-11-24).
    if _any(els, _ANNOUNCE_WORDS) and (_find_dismiss(els) is not None or _has_close(els) or any(
            str(e.get("role") or "").lower() in ("dialog", "alertdialog") for e in els)):
        obstructions.append(ANNOUNCEMENT)
    if _any(banner, _PRIVACY_WORDS):
        obstructions.append(PRIVACY_CONSENT)
    modal_close = _find_modal_close(els)
    if modal_close:
        obstructions.append(MODAL_POPUP)
    if not obstructions:
        return {"present": False, "obstructions": [], "blocking": False,
                "needs_user_attention": False, "reason": "", "dismiss_target": None}
    dismiss = modal_close or _find_dismiss(els)
    return {"present": True, "obstructions": obstructions, "blocking": True,
            "needs_user_attention": dismiss is None,
            "reason": "" if dismiss else "obstruction_no_safe_dismiss",
            "dismiss_target": dismiss}


def _attn(reason: str, *, otype: str = "") -> dict[str, Any]:
    return {"present": True, "obstructions": [otype] if otype else [],
            "blocking": True, "needs_user_attention": True, "reason": reason,
            "dismiss_target": None}
