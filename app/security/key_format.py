"""What a pasted API key really is, and what a provider's refusal of it means.

A user created a new Gemini key, pasted it, and was told only 「連線失敗（HTTP 400）」.
Google's own answer behind that 400 was API_KEY_INVALID - the key as received was not
a key - and the user could not tell whether the key, the free tier or 小言 was at
fault. Two things follow:

* `clean` takes the key out of what was pasted: full-width characters, invisible
  spaces, quotes and line breaks are removed, and a key found inside a longer paste
  (「我的金鑰：AIza…」) is kept alone. A paste that does not look like the provider's
  key is still saved - a key format can change - and the hint is shown only if the
  provider refuses it.
* `explain` turns the provider's refusal into the one thing to do next.
"""

from __future__ import annotations

import re
import unicodedata

_INVISIBLE = re.compile(r"[​-‏  ⁠﻿\s]")
_PATTERNS = {
    # Since 2026-05-28 every key AI Studio creates is an auth key starting 「AQ.」; the
    # older standard keys start 「AIza」. Both are Gemini keys.
    "gemini": re.compile(r"AIza[0-9A-Za-z_\-]{35}|AQ\.[0-9A-Za-z_\-.]{20,}"),
    "claude": re.compile(r"sk-ant-[0-9A-Za-z_\-]{20,}"),
    "openrouter": re.compile(r"sk-or-[0-9A-Za-z_\-]{20,}"),
    "openai": re.compile(r"sk-(?!ant-|or-)[0-9A-Za-z_\-]{20,}"),
}
_SHAPE = {
    "gemini": "Gemini 金鑰以 AQ. 開頭（新式）或 AIza 開頭、共 39 個字元（舊式）",
    "claude": "Claude 金鑰以 sk-ant- 開頭",
    "openrouter": "OpenRouter 金鑰以 sk-or- 開頭",
    "openai": "OpenAI 金鑰以 sk- 開頭",
}
GEMINI_KEY_PAGE = "aistudio.google.com/apikey"

# How to copy the key itself - said whenever what was pasted is not a key. New users
# kept pasting what sits NEXT TO the key on AI Studio's page (2026-10-09, twice): the
# project name gen-lang-client-…, the project number, the masked tail …Ab3d, the key's
# name. Google refuses those as API_KEY_INVALID and the old reply told them to wait
# a minute, which could never help.
HOW_TO_COPY = {
    "gemini": (f"正確做法：打開 {GEMINI_KEY_PAGE} → 按「建立 API 金鑰」（Create API key）→ "
               "在跳出的視窗按「複製」，整串很長、以 AQ. 開頭 → 貼到這裡。"
               "列表上的 …Ab3d 是遮住的尾碼、gen-lang-client-… 是專案名稱，都不是金鑰。免費金鑰也可以用。"),
    "openai": "正確做法：到 platform.openai.com/api-keys 按「Create new secret key」，建立當下按複製（sk- 開頭的整串）。",
    "claude": "正確做法：到 console.anthropic.com 的 API Keys 建立金鑰，建立當下按複製（sk-ant- 開頭的整串）。",
    "openrouter": "正確做法：到 openrouter.ai/keys 建立金鑰並複製（sk-or- 開頭的整串）。",
}
_NAMES = {"gemini": "Google Gemini", "openai": "OpenAI", "claude": "Claude", "openrouter": "OpenRouter"}


def what_was_pasted(provider: str, text: str) -> str:
    """When the paste is clearly something other than this provider's key, what it is
    (in plain words, with what to do); else ""."""
    t = str(text or "").strip()
    low = t.lower()
    for other, pattern in (("claude", _PATTERNS["claude"]), ("openrouter", _PATTERNS["openrouter"]),
                           ("openai", _PATTERNS["openai"]), ("gemini", _PATTERNS["gemini"])):
        if other != provider and pattern.fullmatch(t):
            return (f"你貼的是 {_NAMES[other]} 的金鑰，不是 {_NAMES.get(provider, provider)} 的。"
                    f"請在上面切到「{_NAMES[other]}」分頁再貼，或改貼 {_NAMES.get(provider, provider)} 的金鑰。")
    if re.fullmatch(r"gen-lang-client-\d+", low) or (
            re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", low) and "-" in low and any(c.isdigit() for c in low)):
        return "你貼的是 Google 的「專案名稱」，不是金鑰。"
    if re.fullmatch(r"\d{6,}", t):
        return "你貼的是一串數字（專案編號），不是金鑰。"
    if any(m in t for m in ("…", "...", "*", "•", "●")):
        return "你貼的是被遮住的金鑰（中間有 … 或 *），那只是畫面上顯示的尾碼，要按「複製」按鈕才拿得到整串。"
    if low.startswith(("http://", "https://", "www.")) or "googleapis.com" in low or "aistudio" in low:
        return "你貼的是網址，不是金鑰。"
    if low.startswith("ya29.") or low.startswith("gocspx-") or low.endswith(".apps.googleusercontent.com"):
        return "你貼的是 Google 登入用的憑證（不是 API 金鑰）。"
    if "/keys/" in low or low.startswith("projects/"):
        return "你貼的是金鑰的「名稱路徑」（projects/…/keys/…），不是金鑰本身。"
    if "api_key" in low or low.startswith("$"):
        return "你貼的是程式範例裡的變數名稱（例如 GEMINI_API_KEY），不是金鑰本身。"
    if re.search(r"[\u4e00-\u9fff]", t) or (" " in t.strip() and len(t) < 40):
        return "你貼的是一段文字或金鑰的名稱，不是金鑰本身。"
    return ""


def _without_hidden(text: str) -> str:
    """Text with every invisible formatting character taken out, wherever it sits: a
    soft hyphen or a direction mark copied from a web page in the MIDDLE of a key
    made Google refuse a key the person had copied whole."""
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


def find_key(text: str, provider: str = "") -> tuple[str, str]:
    """(provider, key) of the one API key found anywhere in `text` - the chosen
    provider's first, then any other's - or ("", "")."""
    flat = _without_hidden(unicodedata.normalize("NFKC", str(text or "")))
    order = [provider] if provider in _PATTERNS else []
    order += [p for p in ("gemini", "claude", "openrouter", "openai") if p not in order]
    for p in order:
        found = set(_PATTERNS[p].findall(flat))
        if len(found) == 1:
            return p, found.pop()
    return "", ""


def clean(provider: str, raw: str) -> tuple[str, str]:
    """(the key to store, a hint about its shape or "")."""
    text = _without_hidden(unicodedata.normalize("NFKC", str(raw or "")))
    text = text.strip().strip("「」『』\"'`“”‘’()（）[]【】<>")
    pattern = _PATTERNS.get(provider)
    if pattern is not None:
        found = pattern.findall(text)
        if len(set(found)) == 1:
            return found[0], ""
    key = _INVISIBLE.sub("", text).strip("「」『』\"'`“”‘’")
    hint = ""
    named = what_was_pasted(provider, text) or what_was_pasted(provider, key)
    if named:
        # The box shows only dots: say how what arrived begins, so the person can see
        # what was pasted (it is not a key, so its first characters give nothing away).
        return key, named + f"（貼進來的開頭是「{key[:8]}」）" + HOW_TO_COPY.get(provider, "")
    if provider == "gemini":
        if not key.startswith(("AIza", "AQ.")):
            hint = (f"這看起來不像 Gemini 金鑰（{_SHAPE['gemini']}；貼進來的共 {len(key)} 個字、"
                    f"開頭是「{key[:6]}」）。")
        elif key.startswith("AIza") and len(key) != 39:
            hint = (f"金鑰長度不對：舊式 Gemini 金鑰（AIza 開頭）共 39 個字元，你貼的是 {len(key)} 個字元，"
                    "可能少複製或多複製了。")
    elif provider in _SHAPE and pattern is not None and not pattern.fullmatch(key):
        hint = f"這看起來不像這家的金鑰（{_SHAPE[provider]}）。"
    return key, hint


def explain(provider: str, status, detail: str) -> str:
    """The provider's refusal in plain words, or "" when it is not one of these."""
    text = str(detail or "")
    low = text.lower()
    if "api_key_invalid" in low or "api key not valid" in low or "invalid api key" in low \
            or "incorrect api key" in low or "invalid x-api-key" in low:
        if provider == "gemini":
            return ("Google 說這把金鑰無效。最常見的原因：① 剛建立的金鑰要等 1～2 分鐘才會生效，稍等再試一次；"
                    f"② 複製時少了字或多了空白（{_SHAPE['gemini']}）；"
                    f"③ 到 {GEMINI_KEY_PAGE} 重新按「複製」再貼一次。免費金鑰也可以用。")
        return f"服務商說這把金鑰無效，請重新複製完整的金鑰再貼一次（{_SHAPE.get(provider, '')}）。"
    if "access_token_type_unsupported" in low:
        # The new auth keys (AQ.) are refused this way on some accounts; Google's forum
        # has many such reports and no fix yet. A fake key gets the same answer, so it
        # is also what a mistyped AQ. key looks like.
        return ("這是 Google 的新式金鑰（AQ. 開頭），Google 這次沒有接受它。可能原因：① 剛建立要等 1～2 分鐘；"
                "② 複製不完整；③ Google 對部分帳號的新式金鑰還有已知問題（官方論壇有很多人回報）。"
                f"可以先到 {GEMINI_KEY_PAGE} 再建立一把試試，或改用 OpenAI 金鑰。")
    if "api_key_expired" in low or "expired" in low and "key" in low:
        return "這把金鑰已經過期或被刪除了，請重新建立一把。"
    if "service_disabled" in low or "has not been used in project" in low or "is disabled" in low:
        return ("這把金鑰所在的 Google 專案沒有開啟 Gemini API。"
                f"請改到 {GEMINI_KEY_PAGE} 建立金鑰，那裡建立的會自動開好，免費也能用。")
    if "location is not supported" in low or "user location" in low:
        return ("Google 目前不在你所在的地區提供這個服務；如果有開 VPN 或公司網路走國外線路，"
                "關掉再試一次。")
    if "api_key_http_referrer_blocked" in low or "referer" in low and "blocked" in low \
            or "api_key_service_blocked" in low:
        return ("這把金鑰設了使用限制（只允許特定網站或服務），小言用不了。"
                f"請到 {GEMINI_KEY_PAGE} 建立一把沒有限制的金鑰。")
    return ""
