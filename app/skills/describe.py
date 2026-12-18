"""小言 writes the skill's card copy instead of pasting back what was typed.

A taught skill's description was the owner's own instruction, verbatim. For
「把我講的看屋心得整理成優點缺點追蹤事項三段」 that reads well enough by accident.
For 「做某事」 it does not, and neither does it once the skill is on a public
marketplace where the description is the only thing another person has to decide
whether to install it: an instruction is addressed to 小言, a description is
addressed to a reader.

So the model writes one sentence saying what the skill does. Three rules it must
hold to, and the rest of this module exists to enforce them rather than trust them:

- It describes only what the owner actually said. No capabilities are added, and a
  description that claims something the instruction never mentioned is worse than
  the raw instruction, because it will be believed.
- With no provider, no key or no network it returns nothing and the caller keeps
  the owner's own words. It never invents a description offline and never blocks
  the teaching of a skill on a network call.
- The owner's exact request is untouched. It stays in SKILL.md's Owner Request
  section, which is what the skill actually runs on.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

MAX_NAME = 12
MAX_DESCRIPTION = 40

_SYSTEM = (
    "你在幫一個叫小言的電腦助理整理『技能卡片』。使用者剛教了小言一件事，"
    "你要用一句話說明這個技能會做什麼，給別人看的。規則："
    "(1) 只能根據使用者說的內容，不可以自己加上他沒提到的能力；"
    "(2) 用繁體中文，一句話，最多 " + str(MAX_DESCRIPTION) + " 個字，不要句號結尾；"
    "(3) 用『做什麼』的語氣描述，不要用『請你』『幫我』這種對助理說話的語氣；"
    "(4) 不要加引號、不要條列、不要解釋你在做什麼。"
    "只輸出那一句話，不要有別的字。"
)

_NAME_SYSTEM = (
    "使用者教了小言一個技能。用最多 " + str(MAX_NAME) + " 個繁體中文字，"
    "取一個好懂的技能名稱，像 App 的名字一樣。只輸出名稱本身，不要標點、不要說明。"
)

# The model occasionally answers in the shape it was asked about rather than with
# the answer. These are the openings that mean it did.
_NOT_AN_ANSWER = ("好的", "沒問題", "以下是", "這個技能", "我會", "當然", "根據")


def _clean(text: str, limit: int) -> str:
    out = str(text or "").strip()
    out = out.split(chr(10))[0].strip()
    # Looped, because these interleave: 「整理看屋心得成三段」。 has a full stop OUTSIDE
    # the closing bracket, so one pass of each left the bracket behind.
    for _ in range(4):
        stripped = re.sub(r"[。.！!，,、；;]+$", "", out.strip("「」『』\"'`*# ")).strip()
        if stripped == out:
            break
        out = stripped
    if not out or len(out) > limit * 2:
        return ""
    if any(out.startswith(word) for word in _NOT_AN_ANSWER):
        return ""
    return out[:limit]


def _ask(provider, system: str, user: str) -> str:
    """One short text turn. Any failure is silence, never a made-up answer."""
    try:
        messages = provider.build_initial_messages(system, user)
        response = provider.generate(messages, [])
    except Exception as exc:  # noqa: BLE001 - describing a skill must never break teaching it
        logger.info("skill description unavailable: %s", type(exc).__name__)
        return ""
    return str(getattr(response, "text", "") or "")


def _fast_provider():
    from app.agent import model_router
    from app.agent.providers.select import build_provider_for
    from app.db import database

    name = str(database.get_setting("ai_provider", "") or "").strip()
    if not name:
        return None
    provider, _reason = build_provider_for(name)
    if provider is None:
        return None
    model = model_router.select_model(name, model_router.FAST)
    if model:
        provider.model = model
    return provider


def write_card_copy(prompt: str, *, name: str = "",
                    provider: Optional[Any] = None) -> dict[str, str]:
    """A short name and a one-line description for what the owner just taught.

    Returns ``{"name": ..., "description": ...}`` with empty strings for whatever
    could not be written. The caller keeps its own values for those -- an empty
    string here means 「I could not」, and must not be stored as a description.
    """
    instruction = str(prompt or "").strip()
    if not instruction:
        return {"name": "", "description": ""}
    try:
        provider = provider or _fast_provider()
    except Exception as exc:  # noqa: BLE001
        logger.info("no provider for skill description: %s", type(exc).__name__)
        provider = None
    if provider is None:
        return {"name": "", "description": ""}

    description = _clean(_ask(provider, _SYSTEM, instruction), MAX_DESCRIPTION)
    written_name = ""
    if not str(name or "").strip():
        written_name = _clean(_ask(provider, _NAME_SYSTEM, instruction), MAX_NAME)
    return {"name": written_name, "description": description}


# Capabilities worth checking a description against, each as the set of words that
# mean the same claim. Grouped rather than listed flat because 「發到臉書」 and
# 「發布至臉書」 are one claim, and a literal word-for-word check called the second
# one an invention of the first -- rejecting a description for being well written.
_CLAIM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("上網", "網路", "線上", "瀏覽器", "查詢網", "搜尋"),
    ("發文", "發布", "發佈", "發到", "發上", "張貼", "貼到", "上架"),
    ("寄", "傳送", "傳給", "送出", "發送", "郵件", "email", "mail"),
    ("刪除", "刪掉", "移除", "清空"),
    ("付款", "下單", "購買", "結帳", "刷卡"),
    ("登入", "帳號", "密碼"),
    ("檔案", "資料夾", "文件", "存檔", "另存"),
)


def describes_only_what_was_said(description: str, prompt: str) -> bool:
    """A cheap guard against a description that promises more than was taught.

    Not a semantic check and not pretending to be one. It catches the specific way
    this goes wrong -- a description naming a capability the instruction never
    mentioned, which on a public marketplace is a claim someone will act on.

    A claim is only an invention when NOTHING in the instruction makes it: matching
    on whole groups means a rephrasing passes and a genuinely new capability does not.
    """
    text = str(description or "").lower()
    said = str(prompt or "").lower()
    for group in _CLAIM_GROUPS:
        if any(word in text for word in group) and not any(word in said for word in group):
            return False
    return True
