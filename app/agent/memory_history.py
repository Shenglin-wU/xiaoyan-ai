"""What the owner's long-term memory USED to say, with when it changed.

A memory corrected or forgotten was simply gone: 「我以前住哪？」 or 「我上次說我女兒
幾年級？」 had nothing to answer from, and an automatic fact that replaced a stated one
could not be put back. Every change of a kept value is written here (the old value, the
new one, the date) - mem0 / Zep keep facts with validity dates the same way (Apache-2.0,
ideas only). Secrets never reach memory, so they never reach this either.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.agent.memory_history")

MAX_ENTRIES = 500
_LOCK = threading.Lock()
# A question about the past: only then are old values offered to the model.
_ASKS_ABOUT_BEFORE_RE = re.compile(r"以前|之前|原本|原來|上次|過去|舊的|本來|改過|換過|那時候")


def _path() -> Path:
    return paths.DATA_ROOT / "memory" / "history.jsonl"


def note_change(kind: str, key: str, old: str, new: str = "", *, why: str = "") -> None:
    """Called where a kept value is overwritten (new) or removed (new == "")."""
    old, new = (old or "").strip(), (new or "").strip()
    if not old or old == new:
        return
    entry = {"at": time.time(), "kind": kind, "key": key, "old": old, "new": new, "why": why}
    try:
        with _LOCK:
            path = _path()
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            _trim(path)
    except OSError as e:
        logger.info("memory history not written: %s", e)


def _trim(path: Path) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    if len(lines) > MAX_ENTRIES * 1.2:
        from app.files import atomic

        atomic.write_text(path, "\n".join(lines[-MAX_ENTRIES:]) + "\n")


def entries(limit: int = 50) -> list[dict]:
    try:
        lines = _path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _day(at: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(at))


def note_for(message: str, limit: int = 6) -> str:
    """Old values, for a question about how things were before; "" otherwise."""
    if not _ASKS_ABOUT_BEFORE_RE.search(message or ""):
        return ""
    found = entries(200)[::-1][:limit]
    if not found:
        return ""
    lines = [f"{_day(e['at'])} 「{e['old']}」" + (f"改成「{e['new']}」" if e.get("new") else "被忘記")
             for e in found]
    return "記憶以前的樣子（新的在前，只在使用者問以前的事時參考）：" + "；".join(lines)
