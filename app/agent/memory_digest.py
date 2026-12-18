"""Once a day: what the owner mentioned in passing, kept as long-term memory.

Memory only grew when the owner said 「記住」. People mention what matters in the middle
of other requests - 「幫我查會考日期，我女兒今年國一」, 「改成竹北的店，我現在都在那邊」 -
and the next day 小言 knew none of it. mem0 extracts facts on every turn; that is one
more model call per message, which a free key cannot afford. This reads the previous
day's own messages once (the first scheduler tick after 03:00), with the facts already
kept, and asks the fast model for durable facts: new ones, and ones that REPLACE a kept
fact (the old value goes to memory_history with the date).

What it keeps is said in one quiet notification, so a wrong guess can be forgotten
(「忘記…」). Secrets are refused exactly as the stated path refuses them; facts about
other people are kept only as the owner's relation to them; routine runs are skipped.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from app.logging_setup import get_logger

logger = get_logger("app.agent.memory_digest")

RUN_AFTER_HOUR = 3
MAX_CHARS = 6000
MAX_FACTS = 8
MAX_KEPT_SHOWN = 80
LAST_RUN_KEY = "memory_digest_last_day"
RETRY_AFTER_S = 30 * 60
_LAST_TRY = {"at": 0.0}
_TAIPEI = timezone(timedelta(hours=8))

PROMPT = """你在整理使用者（小言的主人）昨天跟助理小言說過的話，找出「之後還用得到、關於主人本人」的長期事實。

要記的：主人的家人和關係（女兒今年國一）、常去或住的地方、工作與身分、固定習慣與偏好、
擁有的東西（車種、手機）、正在進行的長期事情（在準備搬家、在學日文）。
不要記的：一次性的要求（幫我查天氣）、別人的私事、密碼／卡號／帳號／驗證碼／身分證、
小言自己的事、對話裡的網頁內容、猜測。只記主人自己說出來的。說的那天是 {day}：「下個月」「明年」「今年」這類相對的時間，
換成實際的年月寫進事實（例：下個月生日 → 2026 年 11 月生日），不然過一陣子就錯了。

已經記得的事實（不要重複；如果昨天的話更新了其中一條，用 replaces 指出舊的那條原文）：
{kept}

昨天主人說的話（每行一句）：
{said}

只回 JSON：{{"facts": [{{"text": "一句完整的事實，用「主人…」或「我…」開頭都可以", "replaces": "舊事實原文或空字串"}}]}}
沒有就回 {{"facts": []}}。最多 {max_facts} 條。"""


def _now() -> datetime:
    return datetime.now(_TAIPEI)


def due(now: Optional[datetime] = None) -> bool:
    from app.db import database

    now = (now or _now()).astimezone(_TAIPEI)
    if now.hour < RUN_AFTER_HOUR:
        return False
    return str(database.get_setting(LAST_RUN_KEY, "") or "") != now.date().isoformat()


def said_yesterday(now: Optional[datetime] = None) -> list[str]:
    """The owner's own messages of the day before (routine runs left out), oldest first."""
    from sqlmodel import select

    from app.db import database
    from app.db.models import Message

    now = (now or _now()).astimezone(_TAIPEI)
    start = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    # Aware UTC: sqlmodel 0.0.4x (what a fresh install gets) refuses a naive value -
    # the fresh-env check caught it before 0.1.73 shipped (recall met the same).
    lo, hi = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    database.init_db()
    with database.get_session() as s:
        rows = s.exec(select(Message).where(Message.role == "user", Message.created_at >= lo,
                                            Message.created_at < hi).order_by(Message.id)).all()
    out, total = [], 0
    for r in rows:
        if str(r.conversation_id or "").startswith("routine-"):
            continue
        text = " ".join(str(r.content or "").split())
        if len(text) < 4 or text in out:
            continue
        out.append(text[:300])
        total += len(out[-1])
        if total > MAX_CHARS:
            break
    return out


def _ask(prompt: str) -> Optional[str]:
    from app.agent import model_router
    from app.agent.providers.gemini import generate_once
    from app.security import keystore

    key = keystore.get_api_key("gemini")
    if not key:
        return None
    body = json.dumps({"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                       "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
                      ).encode("utf-8")
    data = generate_once(model_router.select_model("gemini", model_router.FAST), body, key, timeout=60)
    cand = (data.get("candidates") or [{}])[0]
    return "".join(p.get("text", "") for p in ((cand.get("content") or {}).get("parts") or []))


def _squash(text: str) -> str:
    return re.sub(r"[\s，。、！？!?,.「」]+", "", str(text or "")).lower()


def _already_kept(text: str, kept: list[dict]) -> bool:
    from app.agent import work_notes

    want = _squash(text)
    for m in kept:
        have = _squash(m.get("value"))
        if want == have or (want and want in have) or work_notes.similarity(text, str(m.get("value")))[1] >= 0.75:
            return True
    return False


def digest(said: list[str], *, ask: Optional[Callable[[str], Optional[str]]] = None,
           day: str = "") -> list[dict]:
    """Facts kept from `said`: [{text, replaced}]. Pure apart from memory writes."""
    from app.agent import user_memory
    from app.db import database
    from app.tools import memory as memory_tool

    if not said:
        return []
    kept = [m for m in database.list_user_memories()
            if not str(m.get("key") or "").startswith("rule:") and m.get("key") != "reply_style"]
    prompt = PROMPT.format(kept="\n".join(f"- {m['value']}" for m in kept[:MAX_KEPT_SHOWN]) or "（還沒有）",
                           said="\n".join(said), max_facts=MAX_FACTS,
                           day=day or (_now() - timedelta(days=1)).date().isoformat())
    raw = (ask or _ask)(prompt)
    if not raw:
        return []
    try:
        facts = json.loads(raw).get("facts") or []
    except (ValueError, AttributeError):
        return []
    from app.agent import memory_history

    out = []
    for f in facts[:MAX_FACTS]:
        text = " ".join(str((f or {}).get("text") or "").split())[:120] if isinstance(f, dict) else ""
        if len(text) < 4 or user_memory._looks_secret(text):
            continue
        old = " ".join(str(f.get("replaces") or "").split())
        target = None
        if old:
            matches = [m for m in kept if _squash(old) and (_squash(old) in _squash(m.get("value"))
                                                            or _squash(m.get("value")) in _squash(old))]
            # A fact the owner STATED is never replaced by a guess; it is kept beside it.
            target = matches[0] if len(matches) == 1 and matches[0].get("source") == "inferred" else None
        if target is None and _already_kept(text, kept):
            continue
        if target is not None:
            memory_history.note_change(target.get("kind", ""), target.get("key", ""), target["value"], text,
                                       why="digest")
            database.delete_user_memory(target["id"], record=False)
        row = database.upsert_user_memory(user_memory.FACT, memory_tool._key_for(text), text,
                                          confidence=0.5, source="inferred")
        kept.append(row)
        out.append({"text": text, "replaced": target["value"] if target else ""})
    return out


def _tell(facts: list[dict]) -> None:
    from app.runtime import notifications

    lines = [f"・{f['text']}" + (f"（原本：{f['replaced']}）" if f["replaced"] else "") for f in facts]
    notifications.add("memory", f"從昨天的對話記下 {len(facts)} 件事",
                      "\n".join(lines) + "\n記錯的話跟我說「忘記…」。")


def run(now: Optional[datetime] = None, *, ask: Optional[Callable[[str], Optional[str]]] = None,
        tell: Optional[Callable[[list], None]] = None) -> list[dict]:
    """The daily pass (scheduler). Marked done only once the day's messages were read
    and, when there were any, the model answered - a network failure tries again."""
    from app.db import database

    now = (now or _now()).astimezone(_TAIPEI)
    if not due(now) or time.time() - _LAST_TRY["at"] < RETRY_AFTER_S:
        return []
    _LAST_TRY["at"] = time.time()
    said = said_yesterday(now)
    facts: list[dict] = []
    if said:
        try:
            facts = digest(said, ask=ask, day=(now - timedelta(days=1)).date().isoformat())
        except Exception as exc:  # noqa: BLE001 - tried again on the next tick
            logger.info("memory digest skipped: %s", type(exc).__name__)
            return []
    database.set_setting(LAST_RUN_KEY, now.date().isoformat())
    if facts:
        (tell or _tell)(facts)
    logger.info("memory digest: %d messages read, %d facts kept", len(said), len(facts))
    return facts
