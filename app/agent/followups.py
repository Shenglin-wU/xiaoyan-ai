"""What the morning briefing follows up on: jobs left half done, and long jobs worth
keeping as a skill (CowAgent's follow-up of unfinished tasks and Hermes' skill
suggestions, both MIT, as ideas).

A turn that operated something and ended PARTIAL is noted; the same job done later
clears it. The briefing offers each one once - an offer said every morning is nagging.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.agent.followups")

_KEEP_S = 48 * 3600
_MAX = 30
_LOCK = threading.RLock()


def _path() -> Path:
    return paths.DATA_ROOT / "experience" / "unfinished.json"


def _load() -> list[dict]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(items: list[dict]) -> None:
    from app.files import atomic

    atomic.write_text(_path(), json.dumps(items[-_MAX:], ensure_ascii=False, indent=1))


def _same_job(a: str, b: str) -> bool:
    from app.agent import work_notes

    return work_notes.similarity(a, b)[1] >= 0.5


def note_unfinished(request: str, *, conversation_id: str = "", where: str = "") -> None:
    request = " ".join(str(request or "").split())[:120]
    if not request:
        return
    with _LOCK:
        items = [e for e in _load() if not _same_job(e.get("request", ""), request)]
        items.append({"request": request, "conversation_id": conversation_id,
                      "where": " ".join(str(where or "").split())[:100], "at": time.time(),
                      "offered": False})
        _save(items)


def note_finished(request: str) -> None:
    with _LOCK:
        items = _load()
        kept = [e for e in items if not _same_job(e.get("request", ""), request)]
        if len(kept) != len(items):
            _save(kept)


def pending(limit: int = 3) -> list[dict]:
    """Unfinished jobs from the last two days not offered yet, newest first."""
    cutoff = time.time() - _KEEP_S
    items = [e for e in _load() if float(e.get("at") or 0) >= cutoff and not e.get("offered")]
    return sorted(items, key=lambda e: float(e.get("at") or 0), reverse=True)[:limit]


def skill_suggestions(limit: int = 2) -> list[dict]:
    """Long jobs done more than once (a work note offered again and used), not yet
    suggested as a skill."""
    from app.agent import work_notes

    out = []
    for n in work_notes._load():
        if (int(n.get("used") or 0) >= 1 and int(n.get("rounds") or 0) >= 6
                and not n.get("skill_offered") and not n.get("setback")):
            out.append({"key": n.get("key"), "request": n.get("request"), "rounds": n.get("rounds")})
    return out[:limit]


def mark_offered(unfinished: list[dict], skills: list[dict]) -> None:
    from app.agent import work_notes

    ats = {float(e.get("at") or 0) for e in unfinished}
    if ats:
        with _LOCK:
            items = _load()
            for e in items:
                if float(e.get("at") or 0) in ats:
                    e["offered"] = True
            _save(items)
    keys = {s.get("key") for s in skills}
    if keys:
        with work_notes._LOCK:
            notes = work_notes._load()
            for n in notes:
                if n.get("key") in keys:
                    n["skill_offered"] = True
            work_notes._save(notes)


def section() -> dict:
    return {"status": "ok", "unfinished": pending(), "skills": skill_suggestions()}


def _ago(at: float) -> str:
    hours = (time.time() - at) / 3600
    if hours < 12:
        return "稍早"
    return "昨天" if hours < 36 else "前天"


def summary_lines(found: dict) -> list[str]:
    lines = []
    for e in found.get("unfinished") or []:
        where = f"（停在：{e['where']}）" if e.get("where") else ""
        lines.append(f"沒做完的事：{_ago(float(e.get('at') or 0))}「{e['request']}」只做到一半{where}，"
                     "問他要不要接著做。")
    for s in found.get("skills") or []:
        lines.append(f"常做的事：「{s['request']}」做過不只一次、每次約 {s['rounds']} 步，"
                     "問他要不要記成技能，下次一句話就做。")
    return lines
