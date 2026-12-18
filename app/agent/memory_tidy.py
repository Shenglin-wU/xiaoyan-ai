"""Memory is tidied, not only added to.

The daily digest (memory_digest.py) adds what the owner mentioned and can replace a
guess. Nothing ever looked at the WHOLE of memory: the same thing kept twice in
different words (「我喜歡用繁體中文回覆」 / 「我平常使用繁體中文」), a guess that a later
statement made pointless (「我是房仲」 beside a stated occupation), a guess about a date
that has passed, and fragments that were never a fact (「的那個資料夾」, 「看範例社區2」 -
both found in real memories, 2026-11-12). (Idea after HKUDS/nanobot's 「Dream」 pass,
MIT; none of its code is used.)

What a tidy may do by itself, and what it may not:
- the same fact kept twice becomes one - the one the owner STATED, never the guess;
- a GUESS (source inferred) that is out of date, or says nothing about the owner, goes;
- a fact the owner stated is never removed by a tidy. When it looks out of date or like
  a fragment it is reported as a doubt, and the owner says 「忘記…」 or leaves it.
- rules and learned principles (`rule:` keys, the reply style) are not memory facts and
  are not looked at.
A version is kept before anything changes (memory_versions), so a tidy can be undone.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from app.logging_setup import get_logger

logger = get_logger("app.agent.memory_tidy")

EVERY_DAYS = 7
MIN_FACTS = 6               # below this there is nothing worth asking a model about
MAX_SHOWN = 120
LAST_RUN_KEY = "memory_tidy_last_day"
RETRY_AFTER_S = 6 * 3600
_LAST_TRY = {"at": 0.0}
_TAIPEI = timezone(timedelta(hours=8))
_RANK = {"inferred": 1}     # everything else was said by the owner (stated / explicit / correction)

PROMPT = """你在整理助理對主人的長期記憶。下面每一行是一筆記憶：[編號] 來源｜記下的日期｜內容。
來源「主人說的」是主人親口講的；「猜的」是助理從對話裡推測的。今天是 {today}。

請只找出以下三種，其他一律不動，也不要改寫任何內容：
1. same：兩筆（或多筆）說的是「同一件事」，只是講法不同。keep 填要留下的那一筆（優先留主人說的、講得比較完整的），drop 填其餘的。
   內容不同的事不算（「老婆喜歡芒果」和「老婆喜歡榴槤」是兩件事）。
2. outdated：內容裡有明確的日期或期限，而且已經過了（例如「下週三要交報告」是兩個月前記的）。長期有效的事不算。
3. not_a_fact：根本不是關於主人的一件事，只是一句話的碎片或一次性的指令（例如「的那個資料夾」「看某個影片」）。

只輸出 JSON：
{{"same": [{{"keep": 編號, "drop": [編號]}}], "outdated": [{{"n": 編號, "why": "一句話"}}], "not_a_fact": [{{"n": 編號, "why": "一句話"}}]}}
沒有就給空陣列。

記憶：
{rows}
"""


def _now() -> datetime:
    return datetime.now(_TAIPEI)


def _squash(text: str) -> str:
    return re.sub(r"[\s，。、！？!?,.「」]+", "", str(text or "")).lower()


def _rank(row: dict) -> int:
    return _RANK.get(str(row.get("source") or ""), 2)


def _is_fact(row: dict) -> bool:
    key = str(row.get("key") or "")
    return not key.startswith("rule:") and key != "reply_style"


def _facts() -> list[dict]:
    from app.db import database

    rows = [m for m in database.list_user_memories() if _is_fact(m)]
    return sorted(rows, key=lambda m: int(m.get("id") or 0))


def _ask(prompt: str) -> Optional[str]:
    from app.agent import memory_digest

    return memory_digest._ask(prompt)


def _better(a: dict, b: dict) -> dict:
    """Of two rows saying one thing: what the owner said over a guess, then the fuller
    wording, then the newer."""
    return max((a, b), key=lambda r: (_rank(r), len(str(r.get("value") or "")), str(r.get("updated_at") or "")))


def _same_words(rows: list[dict]) -> list[tuple[dict, dict]]:
    """(keep, drop) for rows whose words are the same once spacing and marks are gone.
    No model is needed for these."""
    seen: dict[tuple, dict] = {}
    out = []
    for row in rows:
        if _is_profile(row):
            # The same words under two profile keys are two facts (home and work in one
            # town): merging them deleted one of the two.
            continue
        words = (str(row.get("kind") or ""), _squash(row.get("value")))
        if not words[1]:
            continue
        if words in seen:
            keep = _better(seen[words], row)
            drop = row if keep is seen[words] else seen[words]
            seen[words] = keep
            out.append((keep, drop))
        else:
            seen[words] = row
    return out


def _is_profile(row: dict) -> bool:
    return str(row.get("kind") or "") == "profile"


_NEGATION_RE = re.compile(r"不|沒|別|非|無|勿")


def _alike(a: dict, b: dict) -> bool:
    """Close enough in words that calling them one fact is safe without the owner: one
    holds the other whole, with the same numbers and as many 「not」s. (Shared character
    pairs were enough before: two phone numbers a digit apart, 喜歡 / 不喜歡 and 週三 /
    週五 each counted as one fact.)"""
    x, y = _squash(a.get("value")), _squash(b.get("value"))
    if not x or not y:
        return False
    if re.findall(r"\d+", x) != re.findall(r"\d+", y):
        return False
    if len(_NEGATION_RE.findall(x)) != len(_NEGATION_RE.findall(y)):
        return False
    return x in y or y in x


def plan(rows: list[dict], ask: Optional[Callable[[str], Optional[str]]] = None) -> Optional[dict[str, list]]:
    """What the model says could be tidied, as rows: {same: [(keep, drop)], outdated:
    [(row, why)], not_a_fact: [(row, why)]}. None when it could not be asked or did not
    answer in the form asked for - that is not 「nothing to tidy」."""
    shown = rows[:MAX_SHOWN]
    if len(shown) < 2:
        return {"same": [], "outdated": [], "not_a_fact": []}
    lines = []
    for n, row in enumerate(shown, 1):
        who = "猜的" if _rank(row) == 1 else "主人說的"
        lines.append(f"[{n}] {who}｜{str(row.get('updated_at') or '')[:10]}｜{row.get('value')}")
    raw = (ask or _ask)(PROMPT.format(today=_now().date().isoformat(), rows="\n".join(lines)))
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None

    def row_of(n) -> Optional[dict]:
        try:
            index = int(n)
        except (TypeError, ValueError):
            return None
        return shown[index - 1] if 1 <= index <= len(shown) else None

    out: dict[str, list] = {"same": [], "outdated": [], "not_a_fact": []}
    for group in data.get("same") or []:
        if not isinstance(group, dict):
            continue
        keep = row_of(group.get("keep"))
        for n in group.get("drop") or []:
            drop = row_of(n)
            if keep is not None and drop is not None and drop is not keep:
                out["same"].append((keep, drop))
    for name in ("outdated", "not_a_fact"):
        for item in data.get(name) or []:
            row = row_of((item or {}).get("n")) if isinstance(item, dict) else None
            if row is not None:
                out[name].append((row, " ".join(str(item.get("why") or "").split())[:60]))
    return out


def tidy(*, ask: Optional[Callable[[str], Optional[str]]] = None) -> dict[str, Any]:
    """Tidy memory now. {merged: [{kept, dropped}], removed: [{value, why}], doubts:
    [{value, why}], version, asked}. Nothing is changed when there is nothing to do."""
    from app.agent import memory_history, memory_versions
    from app.db import database

    rows = _facts()
    merged: list[dict] = []
    removed: list[dict] = []
    doubts: list[dict] = []
    gone: set[int] = set()

    pairs = _same_words(rows)
    dropped_ids = {int(d.get("id") or 0) for _, d in pairs}
    said = plan([r for r in rows if int(r.get("id") or 0) not in dropped_ids], ask)
    asked = said is not None
    said = said or {"same": [], "outdated": [], "not_a_fact": []}

    to_merge: list[tuple[dict, dict]] = list(pairs)
    for keep, drop in said["same"]:
        # The owner's own words are never dropped for a guess: the pair is turned round.
        if _rank(drop) > _rank(keep):
            keep, drop = drop, keep
        if _is_profile(drop):
            # A profile row (name, home, work) is read by its key all over 小言: a tidy
            # never takes one away. The other row goes instead, when it is not one too.
            if _is_profile(keep):
                continue
            keep, drop = drop, keep
            if _rank(drop) != 1 and not _alike(keep, drop):
                doubts.append({"value": str(drop.get("value")), "why": f"可能和「{keep.get('value')}」是同一件事"})
                continue
            to_merge.append((keep, drop))
            continue
        if _rank(drop) == 1 or _alike(keep, drop):
            to_merge.append((keep, drop))
        else:
            # Two things the owner said, in words too far apart to call one fact unasked.
            doubts.append({"value": str(drop.get("value")), "why": f"可能和「{keep.get('value')}」是同一件事"})
    to_remove: list[tuple[dict, str]] = []
    for name, label in (("outdated", "已經過期"), ("not_a_fact", "看起來不是一件要記的事")):
        for row, why in said[name]:
            if _rank(row) == 1 and not _is_profile(row):
                to_remove.append((row, why or label))
            else:
                doubts.append({"value": str(row.get("value")), "why": why or label})

    if not (to_merge or to_remove):
        return {"merged": [], "removed": [], "doubts": doubts, "version": None, "asked": asked}

    version = memory_versions.snapshot("before_tidy")
    if version is None:
        # No way back, so nothing is changed.
        return {"merged": [], "removed": [], "doubts": doubts, "version": None, "asked": asked,
                "reason": "could_not_keep_a_version"}
    with memory_versions.bulk():
        for keep, drop in to_merge:
            drop_id, keep_id = int(drop.get("id") or 0), int(keep.get("id") or 0)
            if drop_id in gone or keep_id in gone or drop_id == keep_id:
                continue
            if database.delete_user_memory(drop_id, record=False):
                gone.add(drop_id)
                memory_history.note_change(str(drop.get("kind")), str(drop.get("key")), str(drop.get("value")),
                                           str(keep.get("value")), why="tidy:same")
                merged.append({"kept": str(keep.get("value")), "dropped": str(drop.get("value"))})
        for row, why in to_remove:
            row_id = int(row.get("id") or 0)
            if row_id in gone:
                continue
            if database.delete_user_memory(row_id, record=False):
                gone.add(row_id)
                memory_history.note_change(str(row.get("kind")), str(row.get("key")), str(row.get("value")), "",
                                           why="tidy:" + why)
                removed.append({"value": str(row.get("value")), "why": why})
    already = {m["dropped"] for m in merged}
    unique: list[dict] = []
    for doubt in doubts:
        if doubt["value"] not in already:
            already.add(doubt["value"])
            unique.append(doubt)
    doubts = unique
    return {"merged": merged, "removed": removed, "doubts": doubts, "version": version, "asked": asked}


def describe(result: dict) -> str:
    """What a tidy did, in words for the owner."""
    merged, removed, doubts = result.get("merged") or [], result.get("removed") or [], result.get("doubts") or []
    if not (merged or removed or doubts):
        return "記憶看過了，沒有重複或過時的，沒動任何一筆。"
    lines = []
    if merged:
        lines.append(f"合併了 {len(merged)} 筆重複的：")
        lines += [f"・「{m['dropped']}」併入「{m['kept']}」" for m in merged[:8]]
    if removed:
        lines.append(f"清掉 {len(removed)} 筆我自己猜的、已經用不到的：")
        lines += [f"・「{r['value']}」（{r['why']}）" for r in removed[:8]]
    if doubts:
        lines.append("這幾筆是你說過的，我沒有動，但看起來可能不用再記："
                     if (merged or removed) else "沒有動任何一筆。不過這幾筆是你說過的，看起來可能不用再記：")
        lines += [f"・「{d['value']}」（{d['why']}）" for d in doubts[:8]]
        lines.append("要清掉就跟我說「忘記…」。")
    if merged or removed:
        lines.append("整理前的版本留著，說「還原記憶」就回到整理前。")
    return "\n".join(lines)


def due(now: Optional[datetime] = None) -> bool:
    from app.db import database

    now = (now or _now()).astimezone(_TAIPEI)
    last = str(database.get_setting(LAST_RUN_KEY, "") or "")
    try:
        if last and (now.date() - datetime.fromisoformat(last).date()).days < EVERY_DAYS:
            return False
    except ValueError:
        pass
    return True


def run(now: Optional[datetime] = None, *, ask: Optional[Callable[[str], Optional[str]]] = None,
        tell: Optional[Callable[[dict], None]] = None) -> Optional[dict]:
    """The weekly pass (scheduler, after the daily digest). Marked done only when the
    model could be asked; a failure is tried again later."""
    from app.db import database

    now = (now or _now()).astimezone(_TAIPEI)
    if not due(now) or time.time() - _LAST_TRY["at"] < RETRY_AFTER_S:
        return None
    _LAST_TRY["at"] = time.time()
    if len(_facts()) < MIN_FACTS:
        database.set_setting(LAST_RUN_KEY, now.date().isoformat())
        return None
    try:
        result = tidy(ask=ask)
    except Exception as exc:  # noqa: BLE001 - tried again later
        logger.info("memory tidy skipped: %s", type(exc).__name__)
        return None
    if not result.get("asked"):
        return None                                   # the model was not reachable: try again later
    database.set_setting(LAST_RUN_KEY, now.date().isoformat())
    if result["merged"] or result["removed"] or result["doubts"]:
        (tell or _tell)(result)
    logger.info("memory tidy: %d merged, %d removed, %d doubts",
                len(result["merged"]), len(result["removed"]), len(result["doubts"]))
    return result


def _tell(result: dict) -> None:
    from app.runtime import notifications

    notifications.add("memory", "我整理了一下記憶", describe(result))
