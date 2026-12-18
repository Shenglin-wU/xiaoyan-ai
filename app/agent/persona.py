"""小言 persona — affects how replies are phrased, NEVER safety or execution.

The persona is read by the response composer and (later) the voice output layer.
It is intentionally small and overridable from settings; it must not influence
risk classification, confirmation, or tool exposure (those are decided locally
in app/agent/safety.py and the tool contract).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

DEFAULT_PERSONA: dict[str, Any] = {
    "name": "小言",
    "tone": "聰明、親切、可靠，帶一點自然乾式幽默",
    "verbosity": "適中",          # 簡潔 | 適中 | 詳細
    "proactive": True,            # 先想替代方案，不自作主張做高風險事
    "confirm_risky_actions": True,  # 與安全規則一致，但不取代它
    "language": "zh-TW",
    "emoji_level": "low",         # none | low | medium — 一般回覆用 low
}


@dataclass(frozen=True)
class Persona:
    name: str = "小言"
    tone: str = "聰明、親切、可靠，帶一點自然乾式幽默"
    verbosity: str = "適中"
    proactive: bool = True
    confirm_risky_actions: bool = True
    language: str = "zh-TW"
    emoji_level: str = "low"

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Persona":
        d = {**DEFAULT_PERSONA, **(data or {})}
        emoji = str(d.get("emoji_level") or "low")
        return cls(
            name=str(d.get("name") or "小言"),
            tone=str(d.get("tone") or DEFAULT_PERSONA["tone"]),
            verbosity=str(d.get("verbosity") or "適中"),
            proactive=bool(d.get("proactive", True)),
            confirm_risky_actions=bool(d.get("confirm_risky_actions", True)),
            language=str(d.get("language") or "zh-TW"),
            emoji_level=emoji if emoji in ("none", "low", "medium") else "low",
        )

    @property
    def max_sentences(self) -> int:
        return {"簡潔": 2, "適中": 4, "詳細": 8}.get(self.verbosity, 4)


def load(settings_value: dict[str, Any] | None = None) -> Persona:
    """Build a Persona from a stored settings dict (or defaults)."""
    return Persona.from_dict(settings_value)


# --- How 小言 addresses the user (使用者自訂稱呼) ---
# A user-set 稱呼 (name / 老闆 / blank). Default blank = 不稱呼 (generic/multi-user).
# Used適度: a short opener prefix for deterministic skills, and a hint injected into
# the loop context_note so the model brings it in naturally — never every sentence.
def address_prefix(title: str | None) -> str:
    """A natural opener like '小明，' from a user 稱呼, or '' when none is set."""
    t = (title or "").strip()
    return f"{t}，" if t else ""


# How often the 稱呼 is said. 78 of the owner's last 174 replies began 「BOSS，」 (plus
# 「已幫 BOSS…」「報告 BOSS」): the fixed replies put it on every line and the model copied
# them; the owner called the replies stiff (2026-11-20). Once in a while, like a person.
TITLE_EVERY_S = 10 * 60
_TITLE_SAID_AT = [0.0]


def title_now(title: str | None) -> str:
    """The 稱呼 when it has not been said for a while (and note it said), else ''."""
    import time

    t = (title or "").strip()
    if not t or time.monotonic() - _TITLE_SAID_AT[0] < TITLE_EVERY_S:
        return ""
    _TITLE_SAID_AT[0] = time.monotonic()
    return t


def stored_title() -> str:
    try:
        from app.db import database

        return str(database.get_setting("user_title", "") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def current_address_prefix() -> str:
    """The opener prefix for the user's stored 稱呼 (`user_title`) when it is time to say
    it again, or ''. Safe: never raises, so a deterministic skill never breaks on it."""
    return address_prefix(title_now(stored_title()))


def spare_the_title(text: str, title: str | None = None) -> str:
    """A reply that opens with the 稱呼 said only minutes ago loses that opener
    (「BOSS，換了」 -> 「換了」); one that uses it otherwise counts as saying it."""
    import re
    import time

    t = (stored_title() if title is None else str(title or "")).strip()
    body = str(text or "")
    if not t or t not in body:
        return body
    lately = time.monotonic() - _TITLE_SAID_AT[0] < TITLE_EVERY_S
    opener = re.match(r"^\s*(?:(?:好的?|收到|了解|明白|沒問題)[，,、！!\s]*)?" + re.escape(t)
                      + r"\s*[，,！!、。:：]?\s*", body)
    if lately and opener and len(body) > opener.end():
        head = re.match(r"^\s*(好的?|收到|了解|明白|沒問題)", body)
        rest = body[opener.end():]
        return (head.group(1) + "，" + rest) if head else rest
    if not lately:
        _TITLE_SAID_AT[0] = time.monotonic()
    return body


def address_directive(title: str | None) -> str:
    """A HARD model instruction: use the user's 稱呼 EXACTLY as the stored characters,
    never translated or rewritten (so 「老闆」 must NOT become 「BOSS」, 「主人」 not
    「Master」). The exactness is non-negotiable — only 'how often to use it' stays
    light. Returns '' when no 稱呼 is set. Pure + testable."""
    t = (title or "").strip()
    if not t:
        return ""
    return (f"使用者的稱呼就是「{t}」這幾個字。要稱呼時請『一字不差』照這幾個字使用,"
            "絕對不要翻譯、改寫、換成英文或其他語言、也不要加註解"
            f"(例如:設定是「{t}」就只能寫「{t}」,不可以把「老闆」寫成「BOSS」、"
            "把「主人」寫成「Master」)。但大多數回覆都不需要稱呼:像朋友說話一樣,久久一次自然帶到就好;"
            f"不要用「{t}，」當每則回覆的固定開頭,也不要寫「已幫{t}…」「報告{t}」這種句子。")


# --- Persona preference learned from conversation (人格 §八) ---
# A LIGHT, long-term preference — NOT a template. It only nudges the tone directive
# the model receives; the model still writes its own words.
_HUMOR_MORE = ("幽默一點", "有趣一點", "輕鬆一點", "可以鬧", "有個性一點", "風趣一點")
_HUMOR_LESS = ("別鬧了", "不要鬧", "正經一點", "認真一點", "不要這麼皮", "少開玩笑")
_FORMAL = ("正式一點", "專業一點", "嚴肅一點")
_CASUAL = ("輕鬆", "隨意一點", "不用那麼正式")
_DIRECT = ("直接講重點", "講重點", "簡短", "別廢話", "不要廢話", "長話短說", "直接說")
_SERIOUS_NOW = ("不要這麼嚴肅",)


def detect_tone_command(text: str) -> dict[str, Any] | None:
    """Detect an explicit tone-adjustment instruction (幽默一點 / 正式一點 / 別鬧了 /
    直接講重點 …). Returns a partial preference dict to merge, or None.

    This recognises an INTENT to change style — it does not store canned replies."""
    t = text or ""
    pref: dict[str, Any] = {}
    if any(w in t for w in _HUMOR_LESS):
        pref["humor"] = "less"
    elif any(w in t for w in _HUMOR_MORE) or any(w in t for w in _SERIOUS_NOW):
        pref["humor"] = "more"
    if any(w in t for w in _FORMAL):
        pref["formality"] = "formal"
    elif any(w in t for w in _CASUAL):
        pref["formality"] = "casual"
    if any(w in t for w in _DIRECT):
        pref["directness"] = "direct"
    return pref or None


def merge_preference(current: dict[str, Any] | None, update: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(current or {})
    out.update(update or {})
    return out
