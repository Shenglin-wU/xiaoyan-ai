"""SKILL: contract_watch — 讀合約裡的關鍵日期，列給你看，你點頭才排提醒。

An estate agent's week runs on dates buried in a PDF nobody re-reads: 斡旋有效期,
簽約, 用印, 完稅, 交屋, 租約起訖, 專任委託期限. Missing one costs money or a client.

Two turns on purpose. It reads the document, shows every date it found WITH the line
it came from, and stops. A reminder for a date 小言 misread is worse than no reminder,
because it will be trusted — so the owner checks the list, and only then does 「排」
book them. Each becomes an ordinary one-off reminder through the existing store, so
they show up in 「有哪些例行任務」 and are cancelled the same way as any other.

Dates already past are listed but never booked.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_contract_watch"

_DOC_EXT = r"(?:docx|doc|odt|pdf|txt|md)"
from app.files import path_text  # noqa: E402

_PATH_RE = path_text.document_path_re(_DOC_EXT)
_CUES = ("到期", "期限", "重要日期", "關鍵日期", "什麼時候", "幾號", "日期",
         "交屋", "斡旋", "租約", "委託期限", "簽約")
_CONTRACT_WORDS = ("合約", "契約", "委託書", "要約", "斡旋", "租約", "合同")
_SCHEDULE_YES = ("排", "好", "可以", "麻煩", "幫我排", "都排", "要")
_SCHEDULE_NO = ("不用", "不要", "先不", "算了", "不需要")
# 「第三個讀錯了」 — the reply invites exactly this and nothing answered it.
_WRONG_WORDS = ("讀錯", "錯了", "不對", "不是", "拿掉", "刪掉", "除掉", "跳過")
# 「只排交屋」 booked all three. Asking for one and getting three is worse than
# asking again.
_ONLY_WORDS = ("只排", "只要", "就好", "就行", "只有", "單排")


_FOLLOW_UP_WORDS = _SCHEDULE_YES + _SCHEDULE_NO + _WRONG_WORDS + _ONLY_WORDS


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    msg = message or ""
    if _PATH_RE.search(msg) and any(cue in msg for cue in _CUES):
        return True
    # The confirm turn: short, and only when a list is actually waiting.
    if len(msg.strip()) > 16:
        return False
    if not any(word in msg for word in _FOLLOW_UP_WORDS):
        return False
    return bool(_pending(context or {}))


def _pending(context: dict) -> list[dict[str, Any]]:
    from app.db import database

    cid = str(context.get("conversation_id") or "")
    if not cid:
        return []
    state = database.get_task_state(cid) or {}
    return list(state.get("contract_dates") or [])


def _remember(conversation_id: str, dates: list[dict[str, Any]], source: str) -> None:
    from app.db import database

    state = database.get_task_state(conversation_id) or {}
    state["contract_dates"] = dates
    state["contract_source"] = source
    database.save_task_state(conversation_id, state)


def _forget(conversation_id: str) -> None:
    from app.db import database

    state = database.get_task_state(conversation_id) or {}
    state.pop("contract_dates", None)
    state.pop("contract_source", None)
    database.save_task_state(conversation_id, state)


def _reply(text: str, reason: str, **meta: Any) -> dict:
    from app.agent import progress

    return {"status": progress.DONE, "friendly_message": text,
            "steps": [], "confirmation": None, "context_update": {},
            "metrics": {"llm_rounds": 0, "tool_calls": 0},
            "meta": {"reason": reason, "tool_loop": False, **meta}}


def _nl() -> str:
    return chr(10)


def _read(message: str, conversation_id: str) -> Optional[dict]:
    from datetime import date

    from app.agent import contract_dates, executor, progress

    match = _PATH_RE.search(message or "")
    if not match:
        return None
    path = match.group(1)
    result = executor.run_tool("file_read_document", {"path": path}, confirmed=False)
    if not result.success:
        # Why it could not be read, in the read route's own words (「有密碼保護」, 「舊格式要
        # 辦公室軟體」…): the code 「needs_office_suite」 was shown beside advice about the path.
        from app.agent.skills import read_document as _read

        return {"status": progress.PARTIAL,
                "friendly_message": _read._failure_message(result),
                "steps": [], "confirmation": None, "context_update": {},
                "metrics": {"llm_rounds": 0, "tool_calls": 1},
                "meta": {"reason": "contract_read_failed", "tool_loop": False}}

    data = result.data or {}
    text = str(data.get("content") or data.get("text") or "")
    found = contract_dates.find_dates(text)
    if not found:
        return _reply("這份檔案裡我沒有找到寫成日期的內容。可能是掃描檔（圖片）或日期寫法特殊，"
                      "你把日期那段貼給我，我一樣可以幫你排。", "contract_no_dates")

    today = date.today()
    ahead = contract_dates.upcoming(found, today=today)
    body = contract_dates.describe(found, today=today)
    nl = _nl()
    if not ahead:
        return _reply(f"這份文件裡的日期都已經過了：{nl}{body}", "contract_all_past")
    _remember(conversation_id, [f.public() for f in ahead], path)
    return _reply(
        f"這份文件裡的日期，還有原文給你對：{nl}{body}{nl}{nl}"
        f"其中 {len(ahead)} 個還沒到。對的話說「排」，我就把它們排成提醒；"
        "有哪個我讀錯了，直接跟我說是哪一個。",
        "contract_dates_found", found=len(found), upcoming=len(ahead))


def _schedule(message: str, conversation_id: str, pending: list[dict[str, Any]]) -> dict:
    from datetime import date, datetime, time, timedelta, timezone

    from app.routines import store

    if any(word in message for word in _SCHEDULE_NO):
        _forget(conversation_id)
        return _reply("好，那就先不排。要的時候再跟我說一聲。", "contract_not_scheduled")

    tz = timezone(timedelta(hours=8))
    booked, skipped = [], []
    for item in pending:
        try:
            on = date.fromisoformat(str(item.get("date")))
        except (TypeError, ValueError):
            continue
        label = str(item.get("label") or "文件日期")
        when = datetime.combine(on, time(9, 0), tzinfo=tz)
        if when <= datetime.now(tz):
            skipped.append(label)
            continue
        try:
            store.create_once(title=label, instruction=f"提醒我：{label}（{on.isoformat()}）",
                              run_at=when)
            booked.append(f"{on.isoformat()} {label}")
        except (ValueError, KeyError):
            skipped.append(label)
    _forget(conversation_id)
    nl = _nl()
    if not booked:
        return _reply("這些日期都已經過了，沒有東西可以排。", "contract_nothing_to_schedule")
    text = f"排好了，{len(booked)} 個提醒，都在當天早上 9 點：{nl}" + nl.join(
        "・" + line for line in booked)
    if skipped:
        text += nl + f"（{len(skipped)} 個已經過了，沒排。）"
    text += nl + "要看全部就說「有哪些例行任務」，不要了就說「某某不用做」。"
    return _reply(text, "contract_dates_scheduled", booked=len(booked))


def _pick(message: str, pending: list[dict[str, Any]]) -> list[int]:
    """Which listed dates does this message name? Indexes into ``pending``."""
    from app.agent import understanding

    chosen: list[int] = []
    ordinal = understanding.parse_ordinal(message or "")
    if ordinal and 1 <= ordinal <= len(pending):
        chosen.append(ordinal - 1)
    for index, item in enumerate(pending):
        label = str(item.get("label") or "")
        if label and label in (message or "") and index not in chosen:
            chosen.append(index)
    return chosen


def _drop(message: str, conversation_id: str, pending: list[dict[str, Any]]) -> dict:
    """Take a misread date off the list and show what is left."""
    from datetime import date

    from app.agent import contract_dates

    picked = _pick(message, pending)
    if not picked:
        return _reply("哪一個讀錯了？跟我說第幾個，或說那一項的名字（例如「交屋」）。",
                      "contract_which_one")
    kept = [item for i, item in enumerate(pending) if i not in picked]
    dropped = [str(pending[i].get("label") or "") for i in picked]
    if not kept:
        _forget(conversation_id)
        return _reply("好，那這份就先不排了。你自己看過再跟我說要排哪些。",
                      "contract_all_dropped")
    _remember(conversation_id, kept, "")
    rows = [contract_dates.FoundDate(
        on=date.fromisoformat(item["date"]), label=item.get("label", ""),
        quote=item.get("quote", ""), kind=item.get("kind", "date")) for item in kept]
    nl = _nl()
    return _reply(
        f"好，「{'、'.join(dropped)}」我拿掉了。剩下這些：{nl}"
        + contract_dates.describe(rows) + nl + "要排就說「排」。",
        "contract_date_dropped", dropped=len(dropped))


def run(message: str, conversation_id: str) -> Optional[dict]:
    msg = message or ""
    pending = _pending({"conversation_id": conversation_id})
    if pending and not _PATH_RE.search(msg) and len(msg.strip()) <= 16:
        if any(word in msg for word in _WRONG_WORDS):
            return _drop(msg, conversation_id, pending)
        if any(word in msg for word in _ONLY_WORDS):
            picked = _pick(msg, pending)
            if picked:
                # 「只排交屋」 booked all three. Only what was named.
                return _schedule("排", conversation_id,
                                 [pending[i] for i in picked])
            return _reply("要排哪一個？跟我說第幾個，或說那一項的名字。", "contract_which_one")
        if any(word in msg for word in _SCHEDULE_YES + _SCHEDULE_NO):
            return _schedule(msg, conversation_id, pending)
    return _read(msg, conversation_id)


SKILL = SkillSpec(
    name="contract_watch",
    intent_description=(
        "使用者給了一份合約/契約/委託書的檔案路徑,要知道裡面的重要日期"
        "(交屋、簽約、完稅、斡旋期限、租約起訖、委託期限),或要把這些日期排成提醒。"
        "本機讀取,列出後等使用者確認才排。"
    ),
    trigger_examples={
        "positive": [r"C:\Users\me\Desktop\合約.pdf 這份合約什麼時候到期",
                     r"看一下 D:\案件\委託書.docx 的重要日期", "排"],
        "negative": ["這份合約什麼時候到期", "幫我算房貸", "每天九點提醒我吃藥"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=("file_read_document",),
    steps=Steps.deterministic(HANDLER),
    output_contract="contract_dates",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=79,
    enabled=True,
    executor_finishes=False,
)
# Registration is performed explicitly by registry.ensure_loaded().
