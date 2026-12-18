"""A job asked on several different days is a habit, wherever it was asked.

`repetition` notices the same request three times in the last sixty messages of ONE
conversation. A report asked for on three Mondays is never three times in sixty
messages, and a conversation started fresh has forgotten what came before. A person
who was asked for the same thing at nine on three mornings says 「要我以後每天九點先
做好嗎？」 - that was the gap (told to the owner 2026-11-10: 「跨天、跨對話的習慣還不會
被注意到」).

This reads only what is already stored - the owner's own messages and when each was
said, across every conversation, for the last thirty days. Nothing new is recorded
and nothing is watched.

Two offers, both a question, both made once:
  * the asks fall at the same time of day, day after day or on the same weekday:
    「要我以後每天早上 9 點先做好嗎？」 - a yes books an ordinary routine;
  * no rhythm, but the job took real steps each time: the keep-it offer `repetition`
    already makes (a skill, with the way it was just done).
A single-step request with no rhythm earns nothing: it is already one sentence.

Never for what talks to 小言 itself (stop, standby, the microphone, the next song),
never for what leaves the computer or removes something, never over an existing
routine for the same job.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.logging_setup import get_logger

logger = get_logger("app.agent.habits")

WINDOW_DAYS = 30
MIN_DAYS = 3
# Each day's first ask within this many minutes of the usual time.
CLOCK_SPREAD_MIN = 60
# A day off the usual time is forgiven when the rest keep it (one in four).
IN_RHYTHM_SHARE = 0.75
# 「day after day」: the last MIN_DAYS asks fall inside this many days.
DAILY_SPAN_DAYS = 7
ROUND_TO_MIN = 30
MIN_CHARS = 5
MAX_CHARS = 120

_TAIPEI = timezone(timedelta(hours=8))
_SKIP_CONVERSATIONS = ("routine-", "bench-")
_WEEKDAY_ZH = "一二三四五六日"

# Talking to 小言 itself, or steering what is already playing: said every day and not a
# job to run by the clock.
_CONTROL_RE = re.compile(
    r"待機|休息|麥克風|語音|收音|聽到|聽得到|在嗎|更新|版本|換一首|下一首|上一首|暫停|繼續播|音量|大聲|小聲|靜音|"
    r"停止|停下|取消|提醒|行程|行事曆|鬧鐘|記住|記得|忘記|忘掉|清空|對話|技能|你學|你會|你能|謝謝|早安|午安|晚安|你好|哈囉")
# The answers a fixed route gives that are worth having ready at a time.
_READY_ANSWERS = frozenset({"weather_direct", "news_list", "real_price_open_data"})
_QUESTION_TAIL_RE = re.compile(r"如何|怎麼樣|怎樣|好不好|是多少|多少|幾度|[嗎呢吧啊喔耶]+$|[?？!！。.]+$")
from app.files import path_text  # noqa: E402

_PATH_RE = path_text.PATH_OR_LINK_RE          # what says WHERE, not what the job is
_SAME_OVERLAP = 0.7
_SAME_JACCARD = 0.5
NEWEST_KEPT = 1500        # the owner's newest requests looked through for a habit


def _now() -> datetime:
    return datetime.now(_TAIPEI)


def _local(at: datetime) -> datetime:
    if at.tzinfo is None:              # SQLite hands back naive UTC
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(_TAIPEI)


def said_lately(now: Optional[datetime] = None, *, days: int = WINDOW_DAYS) -> list[dict]:
    """The owner's own messages of the last `days`, every conversation, oldest first:
    [{text, at}] with `at` in Taiwan time. Routine runs and benchmarks are left out."""
    from sqlmodel import select

    from app.db import database
    from app.db.models import Message

    now = (now or _now()).astimezone(_TAIPEI)
    since = (now - timedelta(days=days)).astimezone(timezone.utc)
    database.init_db()
    # Only the three columns that are read, and only the newest NEWEST_KEPT: every finished
    # reply loaded each whole message of the last 30 days as an object (measured: +80 ms a
    # turn at 6,000 stored messages, growing with use).
    with database.get_session() as s:
        rows = s.exec(select(Message.conversation_id, Message.content, Message.created_at)
                      .where(Message.role == "user", Message.created_at >= since)
                      .order_by(Message.id.desc()).limit(NEWEST_KEPT)).all()
    out = []
    for conversation_id, content, created_at in reversed(rows):
        if str(conversation_id or "").startswith(_SKIP_CONVERSATIONS) or not created_at:
            continue
        text = " ".join(str(content or "").split())
        if MIN_CHARS <= len(text) <= MAX_CHARS:
            out.append({"text": text, "at": _local(created_at)})
    return out


def _bare(text: str) -> str:
    """The request without where it points and without how the question ends."""
    from app.agent import work_notes

    out = _PATH_RE.sub(" ", str(text or ""))
    out = work_notes._PHRASING_RE.sub("", out)
    return _QUESTION_TAIL_RE.sub("", out).strip()


def same_job(a: str, b: str) -> bool:
    """The same thing asked again - stricter than a work note's 「the same kind of job」:
    a post about 端午節 and one about 房地產 share a method, not a habit."""
    from app.agent import work_notes

    (kind_a, _), (kind_b, _) = work_notes._kind(a), work_notes._kind(b)
    if kind_a != kind_b:
        return False
    pa, pb = work_notes._pairs(_bare(a)), work_notes._pairs(_bare(b))
    if not pa or not pb:
        return False
    common = len(pa & pb)
    return (common / min(len(pa), len(pb)) >= _SAME_OVERLAP
            and common / len(pa | pb) >= _SAME_JACCARD)


# A job that leaves the computer is never offered as a standing arrangement: a booked
# routine posts without asking again (booking it IS the go-ahead), so three mornings of
# 「幫我在脆發一篇今日新聞」 answered 「好」 would have become a post every day at ten.
# The list of words in repetition._NEVER_OFFER did not hold 發一篇 / PO / 寄一封信 / 用LINE
# 跟…說 / 上傳 / 買 (review, 2026-11-11): the publish classifier is asked, and messages,
# mail and purchases are read here.
_SENDS_OR_BUYS_RE = re.compile(
    r"寄|傳(?:訊息|簡訊|line|賴|給)|line|(?:跟|和|向|給).{1,10}(?:說|講|回|報告)|回覆|回信|留言|私訊|"
    r"上傳|分享到|貼到|po文|po到|po一|買|訂(?!閱)|付|匯款|轉帳|下單|結帳|預約|報名|投稿|申請", re.I)


def _leaves_the_computer(text: str) -> bool:
    if _SENDS_OR_BUYS_RE.search(text):
        return True
    try:
        from app.agent import publish_intent

        level = str((publish_intent.classify(text) or {}).get("level") or "")
    except Exception:  # noqa: BLE001 - not knowing is not a reason to offer
        return True
    return level in ("publish_content", "schedule_content", "fill_editor", "preview_before_publish")


def offerable(text: str) -> bool:
    from app.agent import repetition

    text = str(text or "")
    return (MIN_CHARS <= len(" ".join(text.split())) <= MAX_CHARS and repetition._is_offerable(text)
            and not _CONTROL_RE.search(text) and not _leaves_the_computer(text))


def _first_of_each_day(asks: list[datetime]) -> list[datetime]:
    days: dict = {}
    for at in sorted(asks):
        days.setdefault(at.date(), at)
    return list(days.values())


def _clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def clock_zh(time_local: str) -> str:
    """「09:00」 → 「早上 9 點」, 「14:30」 → 「下午 2 點半」."""
    hour, minute = (int(p) for p in time_local.split(":")[:2])
    part = ("凌晨" if hour < 5 else "早上" if hour < 12 else "中午" if hour < 13
            else "下午" if hour < 18 else "晚上")
    shown = hour if hour <= 12 else hour - 12
    tail = "" if minute == 0 else "半" if minute == 30 else f" {minute} 分"
    return f"{part} {shown} 點{tail}"


def rhythm(asks: list[datetime], now: Optional[datetime] = None) -> Optional[dict[str, Any]]:
    """When this job is usually asked, or None: {kind: daily | weekdays | weekly,
    weekday, time (when to have it ready), usual (when it is asked), days}.

    The time to have it ready is the half hour at or before the earliest ask, so the
    work is there when the owner would have asked for it."""
    now = (now or _now()).astimezone(_TAIPEI)
    firsts = _first_of_each_day(asks)
    if len(firsts) < MIN_DAYS:
        return None
    minutes = sorted(a.hour * 60 + a.minute for a in firsts)
    usual = minutes[len(minutes) // 2]
    kept = [a for a in firsts if abs(a.hour * 60 + a.minute - usual) <= CLOCK_SPREAD_MIN]
    if len(kept) < MIN_DAYS or len(kept) / len(firsts) < IN_RHYTHM_SHARE:
        return None
    days = sorted(a.date() for a in kept)
    earliest = min(a.hour * 60 + a.minute for a in kept)
    out = {"time": _clock(earliest - earliest % ROUND_TO_MIN),
           "usual": _clock(int(round(usual / ROUND_TO_MIN)) * ROUND_TO_MIN % 1440),
           "days": [d.isoformat() for d in days]}
    weekdays = {d.weekday() for d in days}
    if len(weekdays) == 1:
        # Three of the same weekday are three different weeks.
        return {**out, "kind": "weekly", "weekday": days[0].weekday()}
    if (days[-1] - days[-MIN_DAYS]).days >= DAILY_SPAN_DAYS:
        return None             # the same hour on scattered days is a coincidence
    # 「每天」 needs days that follow one another (a weekend between a Friday and a Monday
    # is no gap): Monday, Wednesday and Friday at nine are three mornings, not every one.
    def follows(a, b) -> bool:
        gap = (b - a).days
        return gap == 1 or (a.weekday() == 4 and gap == 3)

    if not any(follows(a, b) for a, b in zip(days, days[1:])):
        return None
    met_a_weekend = any((days[0] + timedelta(days=i)).weekday() >= 5
                        for i in range((now.date() - days[0]).days + 1))
    if met_a_weekend and all(w < 5 for w in weekdays):
        return {**out, "kind": "weekdays"}
    return {**out, "kind": "daily"}


def find(message: str, *, said: Optional[list[dict]] = None,
         now: Optional[datetime] = None) -> dict[str, Any]:
    """Is `message` something the owner has asked on MIN_DAYS different days?"""
    now = (now or _now()).astimezone(_TAIPEI)
    message = " ".join(str(message or "").split())
    if not offerable(message):
        return {"found": False}
    said = said_lately(now) if said is None else said
    asks = [m["at"] for m in said if m.get("at") and same_job(m.get("text") or "", message)]
    asks.append(now)                       # this turn, whether or not it is stored yet
    days = sorted({a.date() for a in asks})
    if len(days) < MIN_DAYS:
        return {"found": False, "days": len(days)}
    return {"found": True, "example": message, "days": len(days), "rhythm": rhythm(asks, now)}


# ── what a finished turn says about the job ──────────────────────────────

def worth_scheduling(envelope: dict) -> bool:
    """Did this turn produce something a run by the clock could produce again?"""
    meta = envelope.get("meta") or {}
    if str(meta.get("reason") or "") in _READY_ANSWERS:
        return True
    return any(st.get("success") for st in envelope.get("steps") or [])


def took_real_steps(envelope: dict) -> bool:
    """A job with a way of doing it worth keeping: it did something, in two steps or more."""
    from app.agent import work_journal

    steps = [st for st in envelope.get("steps") or [] if st.get("success")]
    return len(steps) >= 2 and work_journal.did_work(steps)


def _already_a_routine(message: str) -> bool:
    try:
        from app.routines import store

        return any(same_job(str(r.get("instruction") or ""), message)
                   for r in store.list_routines())
    except Exception:  # noqa: BLE001 - unsure: stay quiet rather than offer a duplicate
        return True


def _rhythm_words(found: dict) -> tuple[str, str]:
    """(「你最近 3 天都在早上 9 點左右交代」, 「每天早上 8 點半」)."""
    beat = found["rhythm"]
    n = len(beat["days"])
    around, ready = clock_zh(beat["usual"]), clock_zh(beat["time"])
    if beat["kind"] == "weekly":
        day = f"週{_WEEKDAY_ZH[int(beat['weekday'])]}"
        return f"你最近 {n} 個{day}都在{around}左右交代", f"每{day}{ready}"
    if beat["kind"] == "weekdays":
        return f"你最近 {n} 個上班日都在{around}左右交代", f"平日（週一到週五）{ready}"
    return f"你最近 {n} 天都在{around}左右交代", f"每天{ready}"


def offer(found: dict) -> str:
    if not found.get("found"):
        return ""
    if found.get("rhythm"):
        seen, when = _rhythm_words(found)
        return f"「{found['example']}」這件事，{seen}。要我以後{when}先做好嗎？"
    return (f"「{found['example']}」這件事，你在 {found['days']} 天裡都交代過。"
            "要我把它記成一個技能嗎？以後你說一次就好。")


def notice(conversation_id: str, envelope: dict, *, message: str = "",
           now: Optional[datetime] = None) -> tuple[str, dict]:
    """(the line to add to the reply, the habit to remember as pending) or ("", {}).

    Only on a turn that IS the habit and went well, and only for a habit not offered
    before. Nothing is recorded here: the caller says `offered(habit)` when it uses the
    line (a keep-it offer from this same conversation may be said instead)."""
    from app.db import database

    try:
        from app.runtime import proactive

        if proactive.executing_routine():
            return "", {}
        latest = " ".join(str(message or "").split()) or next(
            (str(m.get("content") or "") for m in
             reversed(database.recent_messages(conversation_id, limit=4))
             if m.get("role") == "user"), "")
        found = find(latest, now=now)
        if not found.get("found"):
            return "", {}
        beat = found.get("rhythm")
        if beat and not worth_scheduling(envelope):
            beat = found["rhythm"] = None
        if not beat and not took_real_steps(envelope):
            return "", {}
        if _offered_before(latest) or (beat and _already_a_routine(latest)):
            return "", {}
        habit = {"example": latest, "key": _KEY_PREFIX + latest}
        if beat:
            habit["routine"] = {"kind": beat["kind"], "weekday": beat.get("weekday"),
                                "time": beat["time"]}
        return offer(found), habit
    except Exception as e:  # noqa: BLE001 - noticing must never cost the reply
        logger.debug("habit check skipped: %s", e)
        return "", {}


def offered(habit: dict) -> None:
    """The line was said: this habit is not offered again."""
    from app.agent import repetition

    if habit.get("key"):
        repetition.remember_offer(str(habit["key"]))


def was_offered(message: str) -> bool:
    """Has this job (in these words or others) been offered before - by this module or
    by the conversation's own keep-it offer?"""
    message = " ".join(str(message or "").split())
    return bool(message) and _offered_before(message)


def mark_offered(message: str) -> None:
    """The conversation's own offer was made for this job: it is not offered across days."""
    message = " ".join(str(message or "").split())
    if message:
        offered({"key": _KEY_PREFIX + message})


def suggestion_for(conversation_id: str, envelope: dict, *, message: str = "",
                   now: Optional[datetime] = None) -> tuple[str, dict]:
    """`notice`, said: the offer and its habit, recorded as made."""
    line, habit = notice(conversation_id, envelope, message=message, now=now)
    if line:
        offered(habit)
    return line, habit


_KEY_PREFIX = "days:"


def _offered_before(message: str) -> bool:
    """Offered already, in these words or others: a rephrasing is the same habit."""
    from app.agent import repetition
    from app.db import database

    try:
        made = database.get_setting(repetition._OFFERED_SETTING, None) or []
    except Exception:  # noqa: BLE001 - unsure: stay quiet
        return True
    return any(str(k).startswith(_KEY_PREFIX) and same_job(str(k)[len(_KEY_PREFIX):], message)
               for k in made)


def book(pending: dict) -> dict[str, Any]:
    """The yes to a rhythm offer: the routine(s), made in the store every routine uses.
    {ok, text}."""
    from app.routines import store

    plan = pending.get("routine") or {}
    example = " ".join(str(pending.get("example") or "").split())
    clock = str(plan.get("time") or "")
    if not example or not re.fullmatch(r"\d{2}:\d{2}", clock):
        return {"ok": False, "text": ""}
    # A short name, said back whole in the reply: naming a routine in full is what
    # stops it later, whatever words the name holds.
    title = (_bare(example) or example)[:14].strip() or example[:14]
    common = {"title": title, "instruction": example, "time_local": clock}
    try:
        if plan.get("kind") == "weekly":
            made = [store.create_weekly(weekday=int(plan.get("weekday") or 0), **common)]
            when = f"每週{_WEEKDAY_ZH[int(plan.get('weekday') or 0)]}{clock_zh(clock)}"
        elif plan.get("kind") == "weekdays":
            made = [store.create_weekly(weekday=d, **common) for d in range(5)]
            when = f"平日（週一到週五）{clock_zh(clock)}"
        else:
            made = [store.create_daily(**common)]
            when = f"每天{clock_zh(clock)}"
    except ValueError:
        return {"ok": False, "text": ""}
    if not made or not all(r.get("id") for r in made):
        return {"ok": False, "text": ""}
    return {"ok": True, "routines": made,
            "text": (f"好，以後{when}我會先做「{example}」，做好再跟你說。"
                     f"不想要了就說「{title} 不用做了」。")}


def usual_hours(now: Optional[datetime] = None, *, said: Optional[list[dict]] = None) -> str:
    """「早上 9 點到下午 6 點」 - the hours most of the owner's requests fall in, or ""."""
    said = said_lately(now) if said is None else said
    days = {m["at"].date() for m in said}
    if len(days) < 5 or len(said) < 30:
        return ""                        # too little to call anything usual
    hours = sorted(m["at"].hour for m in said)
    lo, hi = hours[len(hours) // 10], hours[-1 - len(hours) // 10]
    if hi <= lo:
        return ""
    return f"{clock_zh(_clock(lo * 60))}到{clock_zh(_clock((hi + 1) % 24 * 60))}"
