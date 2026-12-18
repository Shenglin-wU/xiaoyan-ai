"""Local social intent for confirming that Xiaoyan received the user's words."""

from __future__ import annotations

import re

from app.agent import progress


_TECHNICAL_TERMS = ("麥克風", "mic", "microphone", "語音診斷", "診斷語音", "收音狀態")
_PATTERNS = (
    re.compile(r"^(?:你)?(?:有|能|可以)?(?:聽到|聽見|聽得到|聽的到)(?:我(?:說話)?)?(?:了)?嗎$", re.I),
    re.compile(r"^(?:剛剛)?(?:有沒有|是否)(?:聽到|聽見)(?:我(?:說話)?)?$", re.I),
)


def is_hearing_check(text: str) -> bool:
    raw = re.sub(r"[\s，,。.!！?？~～、；;：:]+", "", str(text or "")).lower()
    if not raw or any(term in raw for term in _TECHNICAL_TERMS):
        return False
    return any(pattern.fullmatch(raw) for pattern in _PATTERNS)


def message() -> str:
    return "有，我聽到了，也收到你剛剛這句。請繼續說。"


def answer(text: str) -> dict | None:
    if not is_hearing_check(text):
        return None
    return {
        "status": progress.DONE,
        "friendly_message": message(),
        "steps": [],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": "hearing_check", "tool_loop": False},
    }
