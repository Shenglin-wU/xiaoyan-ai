"""Voice Settings (任務-FB §十一) — speech rate / pitch / length / humor knobs.

Default rate is 1.15–1.2 (we use 1.18), allowed range 0.85–1.35. The user can say
講快一點 / 講慢一點 / 簡短說 / 不要念文章 / 正式一點 / 幽默一點 and we nudge the settings
in place. Persisted via the DB settings store; pure helpers here so it is testable.
"""

from __future__ import annotations

from typing import Any

RATE_MIN = 0.85
RATE_MAX = 1.35
RATE_DEFAULT = 1.18
RATE_STEP = 0.12

DEFAULTS: dict[str, Any] = {
    "speech_rate": RATE_DEFAULT,
    "pitch": 1.0,
    "volume": 1.0,
    "response_length": "brief",       # brief | normal
    "humor_style": "contextual_witty",  # contextual_witty | plain
    "read_article_aloud": False,        # never read the whole article by default (§十)
}

# Command cues → setting changes (§十一). Site-agnostic, language-first.
_FASTER = ("講快一點", "說快一點", "快一點", "速度快", "念快", "faster")
_SLOWER = ("講慢一點", "說慢一點", "慢一點", "速度慢", "念慢", "slower")
_BRIEF = ("簡短", "短一點", "講重點", "說重點", "長話短說", "別念那麼長", "簡單說")
_LONGER = ("詳細一點", "說清楚一點", "完整一點", "多說一點")
_NO_ARTICLE = ("不要念文章", "不要念全文", "別念文章", "不要把文章念", "不要朗讀文章")
_FORMAL = ("正式一點", "正經一點", "嚴肅一點", "專業一點")
_PLAYFUL = ("幽默一點", "有趣一點", "輕鬆一點", "風趣一點")


def clamp_rate(rate: float) -> float:
    try:
        r = float(rate)
    except Exception:  # noqa: BLE001
        return RATE_DEFAULT
    return round(max(RATE_MIN, min(RATE_MAX, r)), 3)


def load(stored: Any) -> dict[str, Any]:
    """Merge stored settings over defaults, clamping the rate."""
    out = dict(DEFAULTS)
    if isinstance(stored, dict):
        for k in out:
            if k in stored and stored[k] is not None:
                out[k] = stored[k]
    out["speech_rate"] = clamp_rate(out["speech_rate"])
    return out


def _has(text: str, words) -> bool:
    t = text or ""
    return any(w in t for w in words)


def adjust_from_command(text: str, settings: Any = None) -> dict[str, Any]:
    """Apply any voice-style command in `text` to the settings. Returns
    {settings, changed:[...]} — changed is empty when nothing matched."""
    s = load(settings)
    changed: list[str] = []
    if _has(text, _FASTER):
        s["speech_rate"] = clamp_rate(s["speech_rate"] + RATE_STEP); changed.append("faster")
    if _has(text, _SLOWER):
        s["speech_rate"] = clamp_rate(s["speech_rate"] - RATE_STEP); changed.append("slower")
    if _has(text, _BRIEF):
        s["response_length"] = "brief"; changed.append("brief")
    if _has(text, _LONGER):
        s["response_length"] = "normal"; changed.append("longer")
    if _has(text, _NO_ARTICLE):
        s["read_article_aloud"] = False; changed.append("no_article")
    if _has(text, _FORMAL):
        s["humor_style"] = "plain"; changed.append("formal")
    if _has(text, _PLAYFUL):
        s["humor_style"] = "contextual_witty"; changed.append("playful")
    return {"settings": s, "changed": changed}
