"""Learning from being corrected.

When the owner says 「不對，我是說下午三點」 or 「不要再幫我開新分頁」, 小言 fixed that one
answer and made the same mistake the next day: nothing about the correction was kept.
An assistant worth the name learns what its owner meant.

The rule here only notices that a sentence might be a correction. Whether there is
something to keep is the model's judgement: it reads the previous exchange and the
correction and either writes one standing principle in a sentence, or answers 無 for
a one-off fix (a typo in a number is not a lesson). A principle is kept as a standing
rule in long-term memory (key rule:lesson:…), so it is applied on every later turn,
listed with the other memories, and can be forgotten like any of them. The work runs
beside the reply, and the reply says what was learned only when it was really stored.
"""

from __future__ import annotations

import concurrent.futures
import os
import re
from typing import Callable, Optional

KEY_PREFIX = "rule:lesson:"
WAIT_S = 2.5
_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="lesson")
_PENDING: dict[str, concurrent.futures.Future] = {}
_LATE: dict[str, concurrent.futures.Future] = {}        # not ready in time: said next turn

_CORRECTION_RE = re.compile(
    r"^(?:不對|錯了|不是這樣|你搞錯|搞錯了)|不對[，,。 ]|錯了[，,。 ]|我(?:不是|是)說|我的意思是|"
    r"應該是|不是叫你|你又|不要再|別再|以後不要|下次(?:不要|記得|要)|跟你說過")

_SYSTEM = (
    "你在幫「小言」（使用者電腦上的 AI 管家）從使用者的糾正中學習。"
    "根據上一輪使用者說的話、小言的回覆、以及使用者這次的糾正，判斷有沒有一條以後要長期遵守的原則。\n"
    "有：用一句話寫出原則（15 到 50 個字），寫成小言以後該怎麼做，"
    "例如「使用者說三點沒講上下午時，指的是下午三點」或「寫信給長輩時不要用網路用語」。\n"
    "不要寫只適用這一次的內容（例如某個數字打錯、某個檔名換掉），那種情況回「無」。\n"
    "只回那一句原則，或只回「無」。"
)


def enabled() -> bool:
    """On unless XIAOYAN_LEARN_LESSONS=0 (the offline suite sets it)."""
    return os.environ.get("XIAOYAN_LEARN_LESSONS", "1").strip() not in ("0", "false", "off")


def looks_like_correction(message: str) -> bool:
    return bool(_CORRECTION_RE.search((message or "").strip()))


def _default_call(system: str, user: str) -> Optional[str]:
    from app.agent import model_router
    from app.agent.providers import base as _base
    from app.agent.providers.select import build_provider_for
    from app.providers import provider_config

    name = provider_config.active_provider()
    prov, _err = build_provider_for(name)
    if prov is None:
        return None
    prov.model = model_router.select_model(name, model_router.FAST)
    _base.bind_request(timeout_s=8.0)
    try:
        resp = prov.generate(prov.build_initial_messages(system, user, history=[]), tools=[])
        return (resp.text or "").strip() or None
    finally:
        _base.clear_request()


def _clean(text: str) -> str:
    t = (text or "").strip().strip("「」\"'。 ")
    return t.splitlines()[0].strip() if t else ""


def distil(previous_user: str, previous_reply: str, correction: str, *,
           call: Optional[Callable[[str, str], Optional[str]]] = None) -> str:
    """One standing principle from a correction, or '' when there is nothing to keep."""
    user = (f"上一輪使用者說：{previous_user[:300]}\n"
            f"小言回覆：{previous_reply[:400]}\n"
            f"使用者這次的糾正：{correction[:300]}")
    lesson = _clean((call or _default_call)(_SYSTEM, user) or "")
    if not lesson or lesson.startswith("無") or not (6 <= len(lesson) <= 80):
        return ""
    from app.agent import user_memory

    return "" if user_memory._looks_secret(lesson) else lesson


def store(lesson: str) -> bool:
    """Keep the principle as a standing rule; an existing near-copy is not added twice."""
    from app.agent import user_memory
    from app.db import database

    if not lesson:
        return False
    for m in database.list_user_memories():
        if str(m.get("key") or "").startswith(KEY_PREFIX) and str(m.get("value") or "")[:12] == lesson[:12]:
            return False
    database.upsert_user_memory(user_memory.PREFERENCE, KEY_PREFIX + user_memory._slug(lesson[:24]),
                                lesson, confidence=0.8, source="correction")
    return True


def start(conversation_id: str, message: str, *,
          call: Optional[Callable[[str, str], Optional[str]]] = None) -> bool:
    """If this looks like a correction of the last reply, begin learning from it."""
    if not ((call or enabled()) and looks_like_correction(message)):
        return False
    from app.db import database

    history = database.recent_messages(conversation_id, limit=4)
    last_reply = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
    last_ask = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
    if not last_reply:
        return False

    def work() -> str:
        lesson = distil(last_ask, last_reply, message, call=call)
        return lesson if store(lesson) else ""

    _PENDING[conversation_id] = _POOL.submit(work)
    return True


def collect(conversation_id: str, *, wait_s: float = WAIT_S) -> str:
    """The lesson learned this turn, if it is ready in time. One that was not ready is said
    with the NEXT reply: it was stored and never mentioned, so the owner did not know
    the correction had been taken as a standing rule (and could not object to it)."""
    late = _LATE.get(conversation_id)
    if late is not None and late.done():
        _LATE.pop(conversation_id, None)
        try:
            earlier = late.result() or ""
        except Exception:  # noqa: BLE001
            earlier = ""
        if earlier:
            return earlier
    future = _PENDING.pop(conversation_id, None)
    if future is None:
        return ""
    try:
        return future.result(timeout=wait_s) or ""
    except concurrent.futures.TimeoutError:
        _LATE[conversation_id] = future
        while len(_LATE) > 50:                       # conversations that never came back
            _LATE.pop(next(iter(_LATE)), None)
        return ""
    except Exception:  # noqa: BLE001 - learning must never cost the reply
        return ""


def listing() -> list[dict]:
    """Every principle kept from a correction, newest first (for 「你學到了什麼」)."""
    from app.db import database

    return [m for m in database.list_user_memories() if str(m.get("key") or "").startswith(KEY_PREFIX)]
