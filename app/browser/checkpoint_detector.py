"""Checkpoint / anomaly-verification detector for safe profile reading (S2-4).

When 小言 reads the user's OWN posts on a logged-in site, a security checkpoint,
identity-verification, captcha, two-factor prompt, or account restriction may
appear. The rule is absolute: the MOMENT any such signal shows, STOP reading,
read nothing more, and report honestly — never push through ("絕不硬衝").

This is a pure, offline-testable classifier over the page URL + visible text. It
is intentionally site-agnostic (Traditional-Chinese + English keyword families,
no per-site selector) and biased toward stopping: an uncertain match still stops,
because a false stop is harmless (we just ask the user) while a false continue is
exactly the unsafe behaviour we must prevent.
"""

from __future__ import annotations

from typing import Any

# URL path markers that mean we are NO LONGER on a normal profile/content page but on
# a security/verification/login gate. Substring match on the lower-cased URL.
_URL_MARKERS = (
    "/checkpoint", "checkpoint/", "/recover", "/recovery", "/two_step",
    "/2fa", "/login", "/login.php", "/confirmemail", "/confirm_email",
    "/help/contact", "/disabled", "/suspended",
)

# Visible-text markers (zh-Hant + en). Any one present → checkpoint.
_TEXT_MARKERS = (
    # Traditional Chinese
    "安全檢查", "安全驗證", "確認你的身分", "確認您的身分", "驗證你的身分",
    "請確認是你本人", "請輸入驗證碼", "輸入驗證碼", "兩步驟驗證", "兩階段驗證",
    "帳號被鎖", "帳號已被鎖", "帳號被停用", "帳號已停用", "帳號被限制",
    "暫時被限制", "暫時限制", "限制你的帳號", "暫時無法使用",
    "我們偵測到", "我們注意到", "不尋常的活動",
    "異常活動", "可疑活動", "為了保護你的帳號", "為了保護您的帳號",
    "請完成安全檢查", "完成驗證", "解鎖你的帳號", "我們需要確認",
    # English
    "security check", "confirm your identity", "verify your identity",
    "verify it's you", "verify it is you", "enter the code", "enter security code",
    "two-factor", "two factor", "2-step verification", "two-step verification",
    "unusual activity", "suspicious activity", "we noticed", "we detected",
    "your account has been", "account is restricted", "temporarily restricted",
    "temporarily locked", "account locked", "account disabled", "checkpoint required",
    "complete a security check", "we need to confirm", "captcha",
)


def detect(*, url: str = "", text: str = "") -> dict[str, Any]:
    """Classify whether the current page is a checkpoint / anomaly gate.

    Returns {checkpoint: bool, signal: 'url'|'text'|'', marker, reason}. `checkpoint`
    True means: STOP NOW — do not read, scroll, click or continue. Pure: needs no
    browser, no network.
    """
    low_url = (url or "").lower()
    for m in _URL_MARKERS:
        if m in low_url:
            return {"checkpoint": True, "signal": "url", "marker": m,
                    "reason": f"url_gate:{m}"}
    low_text = (text or "").lower()
    raw_text = text or ""
    for m in _TEXT_MARKERS:
        # zh markers are matched case-sensitively-equivalent (no case in Chinese);
        # en markers are lower-cased. Check both forms cheaply.
        if (m in raw_text) or (m in low_text):
            return {"checkpoint": True, "signal": "text", "marker": m,
                    "reason": f"text_gate:{m}"}
    # The shared account-challenge rule too (2026-12-07): Instagram's /challenge/, Meta's
    # /auth_platform/, a short page that says a code was sent.
    from app.browser import account_challenge

    shared = account_challenge.detect(url=url, text=text)
    if shared.get("challenge"):
        return {"checkpoint": True, "signal": "account_challenge",
                "marker": shared.get("evidence") or shared.get("kind"),
                "reason": f"account_challenge:{shared.get('kind')}"}
    return {"checkpoint": False, "signal": "", "marker": "", "reason": "clear"}
