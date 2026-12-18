"""Account security challenges: ONE judgement for every path (2026-12-07).

A site asks the person who holds the account to prove it is them: a code sent by SMS or
e-mail, an authenticator code, a security check, an unusual-login or new-device check, a
「your account is temporarily restricted」 page. Then automation stops - the holder does it
on the official page (owner, 2026-12-07: 「只要網站要求帳號安全驗證，就必須停止自動化，由真正
的帳號持有人親自處理」).

Before this there were three word lists that disagreed (checkpoint_detector for reading,
session_readiness for the generic obstruction stop, ask_ai for other AIs' pages) and none
of them knew a Meta SMS-code screen: 「輸入 6 位數簡訊確認碼」, 「我們傳送給你的 6 位數代碼」,
「Enter the 6-digit code」, Instagram's /challenge/ address, Meta's /auth_platform/.

What makes a page a challenge, combined (never one word alone):
  - the address is a challenge / checkpoint path of the site;            -> strong
  - a field ASKS for a code (its own name is a code: 確認碼 / 驗證碼 / 安全碼 /
    security code / OTP ...) and the page says a code was sent or must be entered;
  - a heading-like line says so (「確認是你本人」「two-factor authentication」「we sent a
    code」) on a page that has an input for it, or on a short page that is little else.
A long article that merely talks about 「驗證碼」 has none of these: no code field, no
challenge address, and too much else on the page - it is not a challenge.

Pure: needs no browser, no network. Never reads a field's VALUE.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Iterable, Optional
from urllib.parse import urlparse

# Kinds (what the holder is asked to do).
SMS_CODE = "sms_code"
EMAIL_CODE = "email_code"
AUTHENTICATOR = "authenticator_code"
SECURITY_CHECK = "security_check"
UNUSUAL_LOGIN = "unusual_login"
DEVICE_CHECK = "device_check"
RESTRICTED = "account_restricted"
CODE = "verification_code"           # a code of a kind the page does not say

REASON = "security_challenge"        # the obstruction / refusal reason every path uses

# Every runtime action that ACTS on a page (typing, pasting, clicking, keys, choosing,
# submitting, uploading). ONE list: the hold on a challenge page (runtime_router) and the
# pause of a platform (account_guard) had two lists that disagreed - set_field and paste
# were refused on a challenge page but allowed on a paused platform (2026-12-08).
ACTS_ON_THE_PAGE = frozenset({"act_by_ref", "click_visual_target", "type", "press_key", "select_option",
                              "set_field", "commit_action", "upload_file", "upload_image", "paste"})

# -- the address -----------------------------------------------------------------------
_PATH_MARKERS = (
    "/checkpoint", "/challenge", "/auth_platform", "/two_step", "/two_factor", "/two-factor",
    "/twofactor", "/2fa", "/mfa", "/otp", "/accounts/suspended", "/accounts/disabled",
    "/signin/challenge", "/v3/signin/challenge", "/login/device-based", "/confirmemail",
    "/confirm_email", "/security-check", "/securitycheck", "/verify-identity", "/identity/verify",
)


# One word that other sites also use for ordinary pages (a coding 「challenge」, a model
# 「checkpoint」): it counts only as a WHOLE path segment, and - when the page's content is
# known - only on a page that is little else or says so itself (detect).
_GENERIC_MARKERS = frozenset({"/checkpoint", "/challenge", "/otp", "/mfa", "/2fa"})


def _path_marker(url: str) -> str:
    try:
        parts = urlparse(url or "")
        path = (parts.path or "").lower()
        query = (parts.query or "").lower()
    except ValueError:
        return ""
    segments = [seg for seg in path.split("/") if seg]
    for m in _PATH_MARKERS:
        if m in _GENERIC_MARKERS:
            if m[1:] in segments:
                return m
            continue
        if path.startswith(m) or (m + "/") in path or path.endswith(m) or (m + "?") in path:
            return m
    # Meta's code screens also live under a query ("?next=...checkpoint").
    if "checkpoint" in query and "facebook" in (parts.netloc or "").lower():
        return "checkpoint_query"
    return ""


# -- a field that asks for a code ------------------------------------------------------
_CODE_FIELD_RE = re.compile(
    r"確認碼|驗證碼|驗證代碼|安全碼|安全代碼|登入碼|認證碼|一次性(?:密碼|代碼|驗證碼)|動態密碼|簡訊碼|"
    r"^\s*(?:\d|六|四|八)\s*位數?(?:的)?\s*(?:代碼|碼)\s*$|^\s*代碼\s*$|"
    r"\b(?:otp|one[- ]?time (?:code|password|passcode)|security code|confirmation code|"
    r"verification code|login code|authentication code|auth code|2fa code|"
    r"(?:\d|six)[- ]digit code|sms code|text code|passcode|enter (?:the |your |a )?(?:\w+ )?code)\b|"
    r"^\s*code\s*$|輸入(?:代碼|驗證碼|確認碼|安全碼)",
    re.I)
_EDITABLE = {"edit", "textbox", "text field", "searchbox", "combobox", "input", "spinbutton", "document"}
# A search box or a coupon / promo / zip code is not an account code.
_NOT_AN_ACCOUNT_CODE_RE = re.compile(r"搜尋|search|優惠|折扣|促銷|兌換|郵遞區號|郵政|promo|coupon|discount|zip|postal|"
                                     r"qr|條碼|barcode|序號|國碼|country", re.I)


def is_code_field(name: str = "", role: str = "edit") -> bool:
    """Does this field ask for an account verification code? By its own name only."""
    role = str(role or "").lower()
    if role and role not in _EDITABLE:
        return False
    name = " ".join(str(name or "").split())
    if not name or len(name) > 60:
        return False
    if _NOT_AN_ACCOUNT_CODE_RE.search(name):
        return False
    return bool(_CODE_FIELD_RE.search(name))


# -- what the page says ------------------------------------------------------------------
_SENT_RE = re.compile(
    r"(?:已|我們已?|系統已)?(?:將|把)?.{0,14}(?:代碼|確認碼|驗證碼|安全碼|認證碼|登入碼).{0,14}"
    r"(?:傳送|寄送|寄出|寄到|發送|傳到|傳給|送到)|"
    r"(?:傳送|寄送|發送)(?:給|至|到)?(?:你|您).{0,10}(?:代碼|確認碼|驗證碼|安全碼)|"
    r"(?:已|我們已?)(?:寄送|傳送|發送|寄出)(?:了)?.{0,6}(?:代碼|確認碼|驗證碼|安全碼|認證碼)|"
    r"查看(?:你|您)的(?:簡訊|電子郵件|email|信箱)|檢查(?:你|您)的(?:簡訊|電子郵件|email|信箱)|"
    r"輸入.{0,16}(?:\d|六|四|八)\s*位數?.{0,8}(?:碼|代碼)|(?:\d|六|四|八)\s*位數.{0,6}(?:簡訊)?(?:確認碼|驗證碼|代碼|安全碼)|"
    r"we(?:'ve| have)? sent (?:a |the |you a |an )?(?:\d-digit |six-digit |new |security |login |confirmation |verification )?code|"
    r"enter the (?:\d-digit |six-digit |security |confirmation |verification |login |authentication )?code|"
    r"check your (?:text messages|messages|email|inbox|phone)|code (?:was )?sent to|"
    r"resend (?:the )?code|重新傳送(?:確認碼|驗證碼|代碼|安全碼)?|再傳送一次",
    re.I)
_AUTHENTICATOR_RE = re.compile(r"驗證(?:器|應用程式)|身分驗證應用程式|authenticator|authentication app|"
                               r"two-factor|two factor|2-step|two-step|雙重驗證|兩步驟驗證|兩階段驗證|二階段驗證", re.I)
_CHECK_RE = re.compile(
    r"確認(?:這是|是)?(?:你|您)本人|確認(?:你|您)的身[分份]|驗證(?:你|您)的身[分份]|幫助我們確認(?:這個帳號|帳號)(?:屬於|是)(?:你|您)|"
    r"安全檢查|安全驗證|請完成驗證|"
    r"confirm (?:it(?:'|’)?s|that it(?:'|’)?s) you|verify (?:it(?:'|’)?s|that it(?:'|’)?s) you|"
    r"verify your identity|confirm your identity|help us confirm|security check|"
    r"complete a security check|we need to confirm", re.I)
_LOGIN_ALERT_RE = re.compile(r"不尋常的(?:登入|活動)|異常(?:的)?登入|可疑(?:的)?登入|新的登入|"
                             r"unusual (?:login|activity|sign-?in)|suspicious (?:login|activity|sign-?in)|"
                             r"new login|was this you|是你本人嗎|是(?:你|您)嗎", re.I)
_DEVICE_RE = re.compile(r"(?:這部|新的|此)裝置|(?:this|new|unrecognized) device|從另一部裝置|approve (?:from|on) another device|"
                        r"在另一部裝置上(?:核准|確認)", re.I)
_RESTRICTED_RE = re.compile(
    r"(?:你|您)的帳[號户]\S{0,6}(?:已被|已遭|遭到|被|暫時|目前)\S{0,2}(?:停用|停權|鎖定|限制|封鎖|暫停)|"
    r"帳[號户](?:已被|已遭|遭到)(?:停用|停權|鎖定|限制|封鎖|暫停)|暫時(?:被)?(?:限制|封鎖|鎖定)|"
    r"your account (?:has been|is|was) (?:temporarily )?(?:suspended|restricted|disabled|locked|limited)|"
    r"account (?:is )?(?:temporarily )?(?:locked|suspended|restricted)|we(?:'|’)?ve (?:temporarily )?(?:restricted|suspended|locked)",
    re.I)
_EMAIL_RE = re.compile(r"電子郵件|email|e-mail|信箱|inbox", re.I)
_SMS_RE = re.compile(r"簡訊|手機|電話|text message|sms|phone|結尾", re.I)

SHORT_PAGE = 600           # characters: a challenge page is mostly the challenge


def _elements(elements: Optional[Iterable[dict]]) -> list[dict]:
    out = []
    for e in elements or []:
        if isinstance(e, dict) and (e.get("name") or e.get("text") or e.get("label")):
            out.append(e)
    return out


def _label(e: dict) -> str:
    return " ".join(str(e.get("name") or e.get("label") or e.get("text") or "").split())


def _account_platform(url: str) -> bool:
    """Is this address on a platform whose accounts 小言 works with (Facebook, Instagram,
    Threads ...)? There a /checkpoint or /challenge address is the platform's own."""
    try:
        from app.social import account_guard

        host = (urlparse(url or "").netloc or "").lower().split("@")[-1].split(":")[0]
        return bool(host and account_guard.platform_of_host(host))
    except Exception:  # noqa: BLE001 - not known: the other signals decide
        return False


def detect(*, url: str = "", text: str = "", elements: Optional[Iterable[dict]] = None) -> dict[str, Any]:
    """{challenge, kind, evidence, signals} for one page. `elements`: the page's controls
    ({role, name}); `text`: what it says. Values in fields are never looked at."""
    els = _elements(elements)
    labels = [_label(e) for e in els]
    words = "\n".join([str(text or "")] + labels)
    page_len = len(" ".join(words.split()))
    signals: list[str] = []

    marker = _path_marker(url)
    if marker:
        signals.append(f"address:{marker}")
    code_fields = [lab for e, lab in zip(els, labels)
                   if is_code_field(lab, str(e.get("role") or "edit"))]
    if code_fields:
        signals.append("code_field")
    has_input = any(str(e.get("role") or "").lower() in _EDITABLE for e in els)
    sent = _SENT_RE.search(words)
    auth = _AUTHENTICATOR_RE.search(words)
    check = _CHECK_RE.search(words)
    alert = _LOGIN_ALERT_RE.search(words)
    device = _DEVICE_RE.search(words)
    restricted = _RESTRICTED_RE.search(words)
    for name, m in (("code_sent", sent), ("authenticator", auth), ("identity_check", check),
                    ("login_alert", alert), ("device", device), ("restricted", restricted)):
        if m:
            signals.append(name)

    said = sent or auth or check or alert or device
    short = page_len <= SHORT_PAGE
    # A long page (an article, a feed) is a challenge only by its address or a field that
    # asks for a code next to words that say why; words alone never make it one.
    # The address: a path only a verification uses is enough by itself. A generic word
    # (/challenge, /checkpoint ...) is enough when nothing else is known about the page, on
    # a page that is little else, or when the page says so itself - never on a long ordinary
    # page (a coding site's /challenge/ listing).
    content_known = bool(els or str(text or "").strip())
    by_address = bool(marker) and (marker not in _GENERIC_MARKERS or not content_known or short
                                   or bool(said or code_fields or restricted) or _account_platform(url))
    challenge = bool(
        by_address
        or (code_fields and (said or short))
        or (short and said and (has_input or sent or check))
        or (short and restricted)
        or (short and alert and device))

    kind = ""
    evidence = ""
    if challenge:
        if restricted and not (code_fields or sent):
            kind, evidence = RESTRICTED, restricted.group(0)
        elif auth and (not sent or re.search(r"app|應用程式|驗證器", words, re.I))                 and not _SMS_RE.search(words) and not _EMAIL_RE.search(words):
            kind, evidence = AUTHENTICATOR, auth.group(0)
        elif sent or code_fields:
            hit = (sent.group(0) if sent else code_fields[0])
            near = words if len(words) < 2000 else hit
            kind = EMAIL_CODE if (_EMAIL_RE.search(near) and not _SMS_RE.search(near)) else (
                SMS_CODE if _SMS_RE.search(near) else CODE)
            evidence = hit
        elif device:
            kind, evidence = DEVICE_CHECK, device.group(0)
        elif alert:
            kind, evidence = UNUSUAL_LOGIN, alert.group(0)
        elif check:
            kind, evidence = SECURITY_CHECK, check.group(0)
        else:
            kind, evidence = SECURITY_CHECK, marker
    return {"challenge": challenge, "kind": kind, "evidence": (evidence or "")[:60], "signals": signals,
            "code_fields": len(code_fields)}


# -- what was last seen in each browser window -------------------------------------------
# The runtime notes every page it reads; an acting call on a window whose last read was a
# challenge is refused before it reaches the page (runtime_router.execute).
_SEEN: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()
KEEP_S = 6 * 3600


def note_page(window: str, verdict: dict[str, Any], url: str = "") -> None:
    if not window:
        return
    with _LOCK:
        if verdict.get("challenge"):
            _SEEN[str(window)] = {**verdict, "url": url, "at": time.time()}
        else:
            _SEEN.pop(str(window), None)


def on_page(window: str) -> Optional[dict[str, Any]]:
    with _LOCK:
        seen = _SEEN.get(str(window or ""))
        if seen and time.time() - float(seen.get("at") or 0) > KEEP_S:
            _SEEN.pop(str(window), None)
            return None
        return dict(seen) if seen else None


def forget_all() -> None:
    """For tests."""
    with _LOCK:
        _SEEN.clear()


MESSAGE = ("這個網站正在要求帳號持有人做安全驗證（例如輸入簡訊或電子郵件驗證碼、確認是你本人）。"
           "小言不會輸入、讀取或要求驗證碼，也不會按「繼續」或「重新傳送」；請你本人在官方頁面完成驗證。"
           "這個平台的自動操作已經先暫停，驗證完、重新核對帳號後，你明確說恢復我才會繼續。")


def refusal(seen: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    kind = (seen or {}).get("kind") or CODE
    return {"success": False, "executed": False, "error": REASON, "error_type": REASON,
            "challenge_kind": kind, "error_message": MESSAGE}


# -- reading what a runtime call brought back -------------------------------------------------
def page_of(result: Any) -> tuple[str, str, list[dict]]:
    """(url, text, elements) found in a runtime result (a snapshot, a page_after, a read)."""
    if not isinstance(result, dict):
        return "", "", []
    url = str(result.get("url") or result.get("current_url") or "")
    texts: list[str] = []
    elements: list[dict] = []
    budget = [60_000]

    def walk(v: Any, depth: int = 0) -> None:
        if budget[0] <= 0 or depth > 8:
            return
        if isinstance(v, dict):
            role = v.get("role")
            name = v.get("name")
            if isinstance(role, str) and isinstance(name, str) and name:
                elements.append({"role": role, "name": name})
                budget[0] -= len(name)
            for k, x in v.items():
                if k in ("bounds", "clickable_point", "ref", "revision", "automation_id", "value", "runtime_id"):
                    continue          # never a field's value
                if k in ("text", "page_text", "summary") and isinstance(x, str):
                    texts.append(x[:20_000])
                    budget[0] -= len(x[:20_000])
                elif isinstance(x, (dict, list, tuple)):
                    walk(x, depth + 1)
                elif k == "url" and isinstance(x, str) and not url:
                    pass
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x, depth + 1)

    walk(result)
    page_after = result.get("page_after") if isinstance(result.get("page_after"), dict) else {}
    if not url:
        url = str(page_after.get("url") or "")
    return url, "\n".join(texts), elements
