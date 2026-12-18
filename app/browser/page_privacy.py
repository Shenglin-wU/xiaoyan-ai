"""Page privacy gate for read_page (安全審查修正) — pure, offline-testable.

`browser_read_page` 會把頁面正文送進 LLM(雲端)。兩道保護,皆通用、無單站邏輯:

1. ``classify_sensitivity(url, title)`` — 郵件信箱 / 網路銀行·帳務 / 管理後台 /
   帳號安全·金鑰頁 這幾類頁面「不讀」:內容天生是隱私(信件、餘額、token),
   一律誠實拒絕,不送雲端。分類只用通用類別關鍵字,不針對特定網站。
2. ``redact(text)`` — 其餘頁面正文送出前遮罩「長得像秘密」的字串:API key/
   Bearer token/長串 base64·hex/連號卡號。誤遮一小段雜湊無害;漏掉金鑰有害,
   所以寧可保守。
"""

from __future__ import annotations

import re

SENSITIVE = "sensitive"
NORMAL = "normal"

# 通用敏感「類別」關鍵字(比對 url+title 的小寫混合字串)。刻意窄:只擋內容天生
# 隱私的頁面類別,一般文章/影片/商品/論壇不受影響。
_SENSITIVE_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("mail", ("mail.", "/mail", "inbox", "webmail", "收件匣", "郵件", "信箱")),
    ("banking", ("bank", "netbank", "ebank", "銀行", "網銀", "帳單", "billing",
                 "payment", "payments", "invoice", "帳務", "扣款", "轉帳")),
    ("admin", ("/admin", "admin.", "後台管理", "管理後台", "console.", "/console")),
    ("account_security", ("password", "passwd", "兩步驟驗證", "2fa", "api key", "api_key",
                          "apikey", "credentials", "金鑰", "密碼", "token", "私鑰",
                          "secret", "recovery code", "備援碼")),
)

# 「長得像秘密」的樣式(保守遮罩)。
_SECRET_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),                 # Google API key
    re.compile(r"\bAQ\.[0-9A-Za-z_\-.]{20,}"),               # Google auth key (AI Studio, 2026-05+)
    re.compile(r"sk-[0-9A-Za-z_\-]{20,}"),                  # OpenAI 類 key
    re.compile(r"(?i)bearer\s+[0-9A-Za-z._\-]{16,}"),       # Bearer token
    re.compile(r"eyJ[0-9A-Za-z_\-]{20,}\.[0-9A-Za-z_\-]{10,}\.[0-9A-Za-z_\-]{10,}"),  # JWT
    re.compile(r"\b[0-9A-Fa-f]{40,}\b"),                    # 長 hex(私鑰/雜湊)
    re.compile(r"\b(?:\d[ -]?){13,19}\b(?=[^\d]|$)"),       # 連號卡號樣式
)

# An account verification code in what is read (a mail 「你的驗證碼是 123456」, a page that
# shows the code): never sent to the model, kept or said back (2026-12-08). Only the digits
# beside the words that call them a verification code - a stock code, a postcode, a price or
# an order number is left alone.
_CODE_WORDS = (r"(?:驗證碼|確認碼|安全碼|登入碼|認證碼|動態密碼|一次性(?:密碼|代碼|驗證碼)|"
               r"verification code|confirmation code|security code|login code|authentication code|"
               r"one[- ]time (?:code|password|passcode)|passcode|\bOTP\b)")
_CODE_DIGITS = r"(?:[A-Za-z]{1,3}-)?\d(?:[ -]?\d){3,7}"
_NOT_PART_OF_A_NUMBER = r"(?![\d/:-]|[.,]\d)"       # not a date, a clock, a phone, a price
_VERIFICATION_CODE_PATTERNS = (
    re.compile(_CODE_WORDS + r"[^\n]{0,40}?(?<![\d/:.-])(" + _CODE_DIGITS + r")" + _NOT_PART_OF_A_NUMBER, re.I),
    re.compile(r"(?<![\d/:.,-])(" + _CODE_DIGITS + r")" + _NOT_PART_OF_A_NUMBER
               + r"(?=[^\d\n]{0,28}?" + _CODE_WORDS + r")", re.I),
)

_MASK = "▮▮▮(已遮罩)"


def classify_sensitivity(url: str = "", title: str = "") -> dict:
    """{'level': sensitive|normal, 'category': str} — url+title 命中敏感類別即 sensitive。"""
    blob = f"{url} {title}".lower()
    for category, markers in _SENSITIVE_MARKERS:
        if any(m in blob for m in markers):
            return {"level": SENSITIVE, "category": category}
    return {"level": NORMAL, "category": ""}


def redact(text: str) -> tuple[str, int]:
    """遮罩秘密樣式。回 (清理後文字, 遮罩次數)。"""
    if not text:
        return "", 0
    count = 0
    for pat in _SECRET_PATTERNS:
        text, n = pat.subn(_MASK, text)
        count += n
    for pat in _VERIFICATION_CODE_PATTERNS:
        text, n = pat.subn(lambda m: m.group(0).replace(m.group(1), _MASK), text)
        count += n
    return text, count
