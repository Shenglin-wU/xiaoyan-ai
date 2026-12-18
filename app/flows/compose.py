"""小言 writes the steps of a flow itself, instead of waiting to be dictated them.

「我希望她可以自己形成工作流…也要會自己建立工作流」: a flow could only be created by
spelling every step out (「第一步…第二步…」). A goal is what people actually have -
「每週把帶看紀錄整理成表格寄給我」 - and turning that into an ordered list of things
小言 can already do is work 小言 can do.

Three rules this module holds to, the same ones `app.skills.describe` holds to:

- The steps only use what 小言 already has. A step is a sentence the owner could
  have typed on its own; there is no new execution engine, and every step still goes
  through the one agent path with its own safety gate when it runs.
- With no provider, no key or no network it returns nothing. It never invents a
  flow offline, and the caller then asks the owner to say the steps.
- Nothing is saved here. The owner sees the draft and says yes before it exists.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

from app.agent import flow_intent

logger = logging.getLogger(__name__)

MAX_STEP_CHARS = 60

_SYSTEM = (
    "你在幫一個叫小言的 Windows 電腦助理，把使用者的目標拆成可以照著做的步驟。"
    "小言會的事：讀寫本機檔案與資料夾、做 Excel/Word/PDF/簡報、上網搜尋並讀網頁、"
    "操作瀏覽器和已經開著的程式、截圖、算數字、記事情、排提醒。"
    "規則："
    "(1) 每一步都是一句話的指令，像使用者自己打給小言的那樣，最多 "
    + str(MAX_STEP_CHARS) + " 個字；"
    "(2) 2 到 6 步，照先後順序，不要分支、不要條件、不要迴圈；"
    "(3) 只能用上面列的能力，不可以叫小言寄信、付款、發文或登入帳號；"
    "(4) 不要加編號以外的任何說明文字，每行一步，用「1. 」開頭；"
    "(5) 用繁體中文。"
)

# What the model writes when it answered ABOUT the task instead of doing it.
_NOT_A_STEP = ("好的", "沒問題", "以下是", "我會", "當然", "這個流程", "步驟如下")
# Things a flow may not do on the owner's behalf without them asking for it there
# and then. A drafted step is not a place to discover that it sends mail.
_FORBIDDEN = ("寄信", "寄出", "發信", "寄給", "發文", "貼文", "上傳", "付款", "下單",
              "刪除", "登入", "轉帳", "購買")


def _clean_step(line: str) -> str:
    out = str(line or "").strip()
    out = re.sub(r"^\s*(?:第\s*[0-9一二三四五六七八九十]+\s*步|[0-9]{1,2})\s*[.、)）:：-]?\s*", "", out)
    out = out.strip("「」『』\"'`*#- ").strip()
    return out[:MAX_STEP_CHARS]


def _usable(steps: list[str]) -> list[str]:
    keep = []
    for step in steps:
        if not step or any(step.startswith(w) for w in _NOT_A_STEP):
            continue
        if any(word in step for word in _FORBIDDEN):
            # One outward action turns a saved flow into something that acts on the
            # world every time it runs. The owner can still add it by saying it.
            continue
        keep.append(step)
    return keep[:flow_intent.MAX_STEPS]


def _provider():
    """The brain the owner selected - not a hard-coded family.

    A previous version fell back to Gemini whenever the setting was empty, which
    would draft with a provider the owner may not even have a key for."""
    from app.agent.providers.select import select_provider

    provider, _reason = select_provider()
    return provider


def propose(goal: str, *, name: str = "", provider: Optional[Any] = None) -> dict[str, Any]:
    """{steps, reason}. An empty step list means: ask the owner to say the steps."""
    goal = str(goal or "").strip()
    if len(goal) < 4:
        return {"steps": [], "reason": "goal_too_short"}
    try:
        provider = provider or _provider()
    except Exception as exc:  # noqa: BLE001 - drafting must never break the turn
        logger.info("no provider to draft a flow: %s", type(exc).__name__)
        provider = None
    if provider is None:
        return {"steps": [], "reason": "no_provider"}
    ask = (f"流程名稱：{name}\n" if name else "") + f"使用者的目標：{goal}"
    try:
        messages = provider.build_initial_messages(_SYSTEM, ask)
        response = provider.generate(messages, [])
        text = str(getattr(response, "text", "") or "")
    except Exception as exc:  # noqa: BLE001
        logger.info("flow draft unavailable: %s", type(exc).__name__)
        return {"steps": [], "reason": "provider_failed"}
    steps = _usable([_clean_step(line) for line in text.splitlines()])
    if len(steps) < 2:
        return {"steps": [], "reason": "not_enough_steps"}
    return {"steps": steps, "reason": ""}
