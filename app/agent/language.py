"""User-facing language guard: replies the user READS must be Traditional Chinese
(Taiwan), regardless of which provider produced them (Gemini / Claude / OpenAI).

Only the user-visible text is governed — internal logs / traces stay as-is. Translation
runs through an INJECTED callable (the active provider); when none is available it
SAFE-DEGRADES (returns the text unchanged) rather than blocking. Never raises.
"""

from __future__ import annotations

import re
from functools import lru_cache

_CJK = re.compile(r"[一-鿿㐀-䶿豈-﫿]")
_LATIN_WORD = re.compile(r"[A-Za-z]{2,}")
# 臺 / 台 place names. The rule is not 「always prefer 台」 — that turned 臺北醫學大學
# into 台北醫學大學, rewriting a proper name — but 「keep whichever form the source
# already used」: the conversion table maps 台北 to 臺北 even though the input needed
# no fixing at all.
_TAIWAN_PLACE_VARIANTS = ("臺灣", "臺北", "臺中", "臺南", "臺東", "臺西")


@lru_cache(maxsize=1)
def _s2tw_converter():
    """Return the local OpenCC converter when available.

    User-visible text must not depend on another provider round merely to fix its
    script.  OpenCC is a small local dependency already used by the voice path.
    """
    try:
        import opencc  # type: ignore

        # s2tw: script-only, Taiwan variants. NOT s2t, whose table prefers the
        # formal variants and therefore CORRUPTED text that was already Traditional
        # — every reply came out with 纔 for 才 and 小喫 for 小吃. NOT s2twp either,
        # which also rewrites vocabulary (通過 -> 透過, 綁定 -> 繫結).
        return opencc.OpenCC("s2tw")
    except Exception:  # noqa: BLE001 - presentation must never fail the reply
        return None


def has_chinese(text: str) -> bool:
    """True if the text contains any Chinese character.

    Public because more than one caller needs it — the wake-word layer has to know
    whether a name can be pronounced as Mandarin. A second private copy would drift
    from this one, which already covers the extension blocks.
    """
    return bool(_CJK.search(text or ""))


def to_zh_hant(text: str) -> str:
    """Convert Simplified Chinese in user-visible text to Taiwan Traditional.

    URLs, ids and local paths are excluded by callers.  If OpenCC is unavailable,
    keep the original text instead of delaying or dropping the response.
    """
    raw = str(text or "")
    converter = _s2tw_converter()
    if converter is None or not _CJK.search(raw):
        return raw
    try:
        converted = converter.convert(raw)
        # Keep every character that was already Traditional. The phrase table converts
        # context, so text that needed no fixing was damaged: 「裡面包含」 contains the
        # phrase 面包 (bread) and came out 「裡麵包含」. A character is taken from the
        # phrase-level result only if that character alone is a Simplified form.
        if len(converted) == len(raw):
            # 台 is a Traditional character in its own right (台幣, 台積電, 舞台): the
            # table maps it to 臺, and 「100 美金大概是 3,278 台幣」 was shown as 臺幣.
            converted = "".join(
                new if (new != old and old != "台" and converter.convert(old) != old) else old
                for old, new in zip(raw, converted))
        # Restore only the place names the SOURCE already wrote with 台. Anything the
        # source wrote as 臺 stays 臺, so proper names survive untouched.
        for formal in _TAIWAN_PLACE_VARIANTS:
            everyday = "台" + formal[1:]
            if everyday in raw:
                converted = converted.replace(formal, everyday)
        return converted
    except Exception:  # noqa: BLE001
        return raw


def is_english_dominant(text: str) -> bool:
    """True when the text is mostly English (so it would read wrong to a zh-Hant user)."""
    t = text or ""
    cjk = len(_CJK.findall(t))
    latin = len(_LATIN_WORD.findall(t))
    if latin == 0:
        return False
    if cjk == 0 and latin >= 2:
        return True
    return latin >= 3 and cjk < latin * 0.3


def ensure_zh_hant(text: str, *, translate=None) -> str:
    """Return text guaranteed user-appropriate: if it's English-dominant and a translate
    callable is given, translate to Traditional Chinese; otherwise return unchanged
    (safe-degrade — the guard never blocks or crashes the reply)."""
    if not text:
        return text
    text = to_zh_hant(text)
    if not is_english_dominant(text):
        return text
    if translate:
        try:
            out = translate(text)
            if out and not is_english_dominant(out):
                return out
        except Exception:  # noqa: BLE001
            pass
    return text
