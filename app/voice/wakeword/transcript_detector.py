"""Transcript-level wake-word detector for the user's chosen assistant name.

This detector only runs on a transcript that a client already provided. It is
not acoustic always-on wake-word spotting.
"""

from __future__ import annotations

import re

from app.voice.wakeword.base import WakeWordDetector
from app.voice import wake_names

_PREFIX_FILLERS = ("欸", "嘿", "嗨", "hey", "hi", "hello")
_TAIL = r"[\s,，。:：!！?？、]*"
def _configured_wake_word() -> str:
    return wake_names.configured_name()


def _variants(wake_words: list[str] | tuple[str, ...] | None = None) -> list[str]:
    return wake_names.variants(wake_words)


class TranscriptWakeWord(WakeWordDetector):
    name = "transcript_wakeword"

    @property
    def wake_words(self) -> list[str]:  # type: ignore[override]
        return [_configured_wake_word()]

    def capabilities(self) -> dict:
        words = self.wake_words
        return {
            "provider": self.name,
            "supported": True,
            "available": True,
            "enabled": True,
            "mode": "transcript_level",
            "background_acoustic": False,
            "wake_words": words,
            "variants": _variants(words),
            "reason": "只在已取得的語音逐字稿上偵測喚醒詞，不代表背景聲學常駐監聽。",
        }


def detect(transcript: str, wake_words: list[str] | tuple[str, ...] | None = None) -> dict:
    """Return {triggered, command, matched, full} for one transcript."""
    t = (transcript or "").strip()
    if not t:
        return {"triggered": False, "command": "", "matched": "", "full": ""}

    fillers = "|".join(re.escape(f) for f in _PREFIX_FILLERS)
    variants = "|".join(re.escape(w) for w in _variants(wake_words))
    pattern = re.compile(rf"^\s*(?:(?:{fillers})\s*)?({variants}){_TAIL}", re.IGNORECASE)
    m = pattern.match(t)
    if not m:
        return {"triggered": False, "command": "", "matched": "", "full": t}
    return {"triggered": True, "command": t[m.end():].strip(), "matched": m.group(1), "full": t}


def strip_wake_word(transcript: str,
                    wake_words: list[str] | tuple[str, ...] | None = None) -> str:
    res = detect(transcript, wake_words=wake_words)
    return res["command"] if res["triggered"] else (transcript or "").strip()
