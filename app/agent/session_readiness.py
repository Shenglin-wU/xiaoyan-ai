"""Session readiness for external commits (通用化 §五/§七).

Before 小言 performs a real, irreversible external commit (publish / send / submit /
delete / pay …) it must be honest about whether the live session can actually do it.
This module decides readiness and, when not ready, names WHY with a stable reason so
the UI / mobile never pretend a commit happened.

Works for BOTH modes:
  A) someone at the machine — confirms in the chat box, 小言 drives the open browser.
  B) remote (phone) — fine AS LONG AS the host is unlocked, the browser is still
     logged in, the page is operable and there is no 2FA / CAPTCHA.

Site-agnostic. Page blockers (login / CAPTCHA / 2FA) are detected from generic label
keywords over the observed elements — no per-site selector.
"""

from __future__ import annotations

import re
from typing import Any

# Stable reasons surfaced as needs_user_attention.
BROWSER_LOCKED = "browser_locked"
LOGIN_REQUIRED = "login_required"
CAPTCHA_DETECTED = "captcha_detected"
TWO_FACTOR_REQUIRED = "two_factor_required"
COMMIT_BUTTON_DISABLED = "commit_button_disabled"
COMMIT_VERIFICATION_FAILED = "commit_verification_failed"

# NB: use "登入" (not bare "登錄") — "登錄" false-matches "實價登錄" (real-price registry).
#
# A single weak "登入 / login" label is NOT enough to block a human-operation task.
# Logged-in sites often contain incidental login words in ads, account cards, help text,
# stale tabs or cross-site widgets. Treat login as a blocker only when the page looks
# like an actual auth gate, or when no authenticated/app-surface signal is visible.
_LOGIN_GATE_WORDS = ("請先登入", "登入帳號", "請登入", "繼續使用需登入", "輸入密碼",
                     "帳號或密碼", "password", "sign in to", "log in to",
                     "login to", "please sign in", "please log in")
_LOGIN_WEAK_WORDS = ("登入", "sign in", "log in", "login")
_AUTHENTICATED_SURFACE_WORDS = (
    # Generic app/session surface.
    "登出", "logout", "log out", "通知", "設定", "個人檔案", "profile",
    "account", "帳號", "首頁", "home",
    # Generic composer/editor surface.
    "在想些什麼", "想些什麼", "建立貼文", "發佈貼文", "發布貼文",
    "新增貼文", "write something", "what's on your mind", "create post",
    "post composer",
    # Common logged-in social surfaces. These are not selectors; they are positive
    # session signals that prevent a false "not logged in" stop.
    "朋友", "社團", "我的珍藏", "動態回顧", "marketplace", "meta ai",
    "messenger",
)
_CAPTCHA_WORDS = ("我不是機器人", "驗證碼", "captcha", "recaptcha", "i'm not a robot",
                  "human verification", "請完成驗證", "安全驗證")
_TWO_FACTOR_WORDS = ("兩步驟", "兩步驗證", "二階段", "雙重驗證", "驗證碼已傳送", "2fa",
                     "two-factor", "two factor", "authentication code", "verify it's you",
                     "輸入驗證碼", "一次性密碼", "otp")


def _any(elements: list[dict], words) -> bool:
    for e in elements or []:
        label = (e.get("label") or e.get("name") or e.get("text") or "")
        low = label.lower()
        if any((w in label) or (w.lower() in low) for w in words):
            return True
    return False


def _count(elements: list[dict], words) -> int:
    n = 0
    for e in elements or []:
        label = (e.get("label") or e.get("name") or e.get("text") or "")
        low = label.lower()
        if any((w in label) or (w.lower() in low) for w in words):
            n += 1
    return n


def _has_auth_surface(elements: list[dict]) -> bool:
    return _any(elements, _AUTHENTICATED_SURFACE_WORDS)


# What only a sign-in page offers. Facebook's logged-out page (「登入」「尋找你的帳號並
# 登入。」「忘記密碼？」「建立新帳號」) read as an AUTHENTICATED surface, because 帳號 is one
# of its words, and a publish to a logged-out account was reported as 「內容還沒完整放進
# 發文框」 (owner, 2026-10-14).
_LOGIN_PAGE_WORDS = ("忘記密碼", "忘記帳號", "建立新帳號", "註冊新帳號", "forgot password",
                     "forgotten password", "create new account", "create account")


# Only a signed-in person sees these: the composer with their name, a sign-out, their
# own profile entry. On Facebook's logged-in feed a small dialog (「關閉／確定／稍後再說」)
# was read as a sign-in wall; with these on the page only a password INPUT counts.
_SIGNED_IN_WORDS = ("在想些什麼", "想些什麼", "what's on your mind", "建立貼文", "登出", "log out",
                    "logout", "你的個人檔案", "your profile")
_PASSWORD_WORDS = ("密碼", "password")
_INPUT_ROLES = ("edit", "textbox", "input", "searchbox", "combobox")


def _password_field(elements: list[dict]) -> bool:
    for e in elements or []:
        role = str(e.get("role") or "").lower()
        label = str(e.get("label") or e.get("name") or e.get("text") or "").lower()
        if role in _INPUT_ROLES and any(w in label for w in _PASSWORD_WORDS):
            return True
    return False


# 「使用手機繼續／透過 Google 帳戶繼續／使用 Apple 繼續」: the sign-in choices a logged-out
# X (and many sites) show instead of a password box. It read as a cookie banner, from
# the footer's policy links (2026-10-19).
_SIGN_IN_CHOICE_RE = re.compile(
    r"(?:使用|透過|以|用)\s*(?:google|apple|facebook|microsoft|line|手機|電話|電子郵件|email)"
    r"\s*(?:帳戶|帳號)?\s*(?:繼續|登入)|continue with (?:google|apple|facebook|phone|email)"
    r"|sign (?:in|up) with", re.IGNORECASE)


def _login_required(elements: list[dict]) -> bool:
    if _any(elements, _SIGNED_IN_WORDS):
        return _password_field(elements)
    if _any(elements, _LOGIN_PAGE_WORDS) and _any(elements, _LOGIN_WEAK_WORDS):
        return True
    # Two or more 「continue with …」 choices: a sign-in wall (one alone can be a comment box).
    if sum(1 for e in elements or [] if _SIGN_IN_CHOICE_RE.search(
            str(e.get("label") or e.get("name") or e.get("text") or ""))) >= 2:
        return True
    if _has_auth_surface(elements):
        # Stronger signals such as a password field still win below. This branch only
        # suppresses weak nav/helper text when the visible page is already an app.
        return _any(elements, ("輸入密碼", "password", "帳號或密碼"))
    if _any(elements, _LOGIN_GATE_WORDS):
        return True
    # Weak login labels are common on normal pages. Require repeated auth-like
    # evidence before stopping the whole task.
    return _count(elements, _LOGIN_WEAK_WORDS) >= 2


SHORT_LABEL = 30
TIGHT_LABEL = 12
_CAPTCHA_STRONG = ("我不是機器人", "captcha", "recaptcha", "i'm not a robot", "human verification")


def _short_labels(elements: list[dict]) -> list[dict]:
    """Only labels short enough to be a heading, a field or a button: a paragraph of an
    article that mentions 「驗證碼」 or 「兩步驟驗證」 is not the page asking for one."""
    return [e for e in elements or []
            if len(str(e.get("label") or e.get("name") or e.get("text") or "")) <= SHORT_LABEL]


def detect_page_blockers(elements: list[dict]) -> dict[str, bool]:
    """Generic scan of observed element labels for login / CAPTCHA / 2FA prompts.

    An account security challenge (a code sent by SMS / e-mail, an authenticator code, a
    security or identity check) is judged by app/browser/account_challenge - the ONE rule
    every path uses (2026-12-07) - and reported as two_factor_required."""
    from app.browser import account_challenge

    short = _short_labels(elements)
    challenge = account_challenge.detect(elements=elements).get("challenge", False)
    # 「驗證碼」 is a CAPTCHA only on what asks for one - a field, a button, a short label
    # beside them - never in a headline about scams (2026-12-07).
    tight = [e for e in short if len(str(e.get("label") or e.get("name") or e.get("text") or "")) <= TIGHT_LABEL
             or str(e.get("role") or "").lower() in ("edit", "textbox", "input")]
    captcha = _any(short, _CAPTCHA_STRONG) or _any(tight, _CAPTCHA_WORDS)
    return {
        "login_required": _login_required(elements),
        "captcha_detected": captcha,
        "two_factor_required": bool(challenge or _any(short, _TWO_FACTOR_WORDS)),
    }


def precommit_check(*, elements: list[dict] | None = None,
                    commit_button_enabled: bool = True,
                    desktop_interactive: bool | None = None) -> dict[str, Any]:
    """Return {ready, reason}. ready=False names a needs_user_attention reason.

    desktop_interactive: pass an explicit value (tests) or leave None to probe the
    live Windows session (locked screen / logged-out => not interactive)."""
    if desktop_interactive is None:
        from app.runtime import session_state
        desktop_interactive = session_state.is_interactive()
    if not desktop_interactive:
        return {"ready": False, "reason": BROWSER_LOCKED}

    blockers = detect_page_blockers(elements or [])
    # 2FA / CAPTCHA / login all require the user — order by specificity.
    if blockers["two_factor_required"]:
        return {"ready": False, "reason": TWO_FACTOR_REQUIRED}
    if blockers["captcha_detected"]:
        return {"ready": False, "reason": CAPTCHA_DETECTED}
    if blockers["login_required"]:
        return {"ready": False, "reason": LOGIN_REQUIRED}
    if not commit_button_enabled:
        return {"ready": False, "reason": COMMIT_BUTTON_DISABLED}
    return {"ready": True, "reason": ""}


# Human wording for each reason.
_ATTENTION_MESSAGE = {
    BROWSER_LOCKED: "Windows 目前可能鎖定或桌面不可操作，我先停下來，沒有送出。",
    LOGIN_REQUIRED: "目標頁看起來需要登入，我先停下來，沒有送出。",
    CAPTCHA_DETECTED: "頁面出現驗證碼或真人驗證，這需要你處理；我先停下來，沒有送出。",
    TWO_FACTOR_REQUIRED: "頁面要求二階段驗證，這需要你處理；我先停下來，沒有送出。",
    COMMIT_BUTTON_DISABLED: "送出按鈕目前不可用，可能內容尚未完整或頁面還沒準備好；我先停下來，沒有送出。",
    COMMIT_VERIFICATION_FAILED: "我嘗試送出後沒有取得成功證據，因此沒有送出，也不會假裝完成。",
    "obstruction_no_safe_dismiss": "頁面有阻擋視窗，但我找不到安全可按的關閉按鈕；我先停下來，沒有送出。",
    "user_permission_required": "頁面要求授權，這需要你決定；我先停下來，沒有送出。",
    "location_permission": "瀏覽器要求位置權限，這需要你決定；我先停下來，沒有送出。",
    "camera_permission": "瀏覽器要求相機權限，這需要你決定；我先停下來，沒有送出。",
    "microphone_permission": "瀏覽器要求麥克風權限，這需要你決定；我先停下來，沒有送出。",
    "download_permission": "瀏覽器要求下載權限，這需要你決定；我先停下來。",
    "legal_high_risk_consent": "頁面出現高風險同意或法律確認，我不能自動按；我先停下來，沒有送出。",
    "delete_confirmation": "頁面出現刪除確認，我不能自動按；我先停下來。",
    "publish_confirmation": "頁面出現平台自己的發布確認，我先停下來，避免誤送。",
}


def attention_message(reason: str) -> str:
    return _ATTENTION_MESSAGE.get(
        reason, f"目前頁面狀態需要你處理（{reason or 'unknown'}），我先停下來，沒有送出。")
