"""Words the owner had to correct after they were heard wrong, kept and used.

「不是開架，是開價」 fixed that one sentence, and the next day 開價 was heard as 開架
again: nothing about the correction was kept. The speech vocabulary was a fixed list in
the source; the owner's own names and trade words were never in it.

What is learned is narrow on purpose. A correction teaches a word only when
  - it is said as a correction of a word (不是 X 是 Y / 是 Y 不是 X / 我說 Y 不是 X),
  - X and Y SOUND alike (same syllables, tones aside - 不是三點是四點 is a change of
    mind, not a mishearing, and teaches nothing), and
  - X is in what the owner was heard to say just before.
The word then leads the spelling hints the recogniser is given (it is a hint: only what
is really heard is written), is listed by 「你學到了什麼」, and can be forgotten.
Kept on this computer only (DATA_ROOT/voice/learned_words.json).
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Optional

from app import paths

MAX_WORDS = 60
HINT_WORDS = 15                 # how many lead the recogniser's hints
_MIN_CHARS, _MAX_CHARS = 2, 8
_LOCK = threading.Lock()
_CACHE: dict = {"mtime": -1.0, "items": []}
_NOTES: dict[str, str] = {}     # conversation -> what to tell the owner with this reply

_CJK = r"一-鿿"
_QUOTES_RE = re.compile(r"[「」『』“”\"'‘’]")
_JOIN_RE = re.compile(r"^[，,、\s]*(?:而)?")
_NOT_RE = re.compile(r"不是")
_WORD_RE = re.compile(rf"^[{_CJK}]+")


def _file() -> Path:
    return Path(paths.DATA_ROOT) / "voice" / "learned_words.json"


def _load() -> list[dict]:
    path = _file()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return []
    with _LOCK:
        if mtime != _CACHE["mtime"]:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = []
            _CACHE.update(mtime=mtime, items=[d for d in data if isinstance(d, dict)] if isinstance(data, list) else [])
        return list(_CACHE["items"])


def _save(items: list[dict]) -> None:
    from app.files import atomic

    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.write_text(path, json.dumps(items, ensure_ascii=False, indent=1))
    with _LOCK:
        _CACHE["mtime"] = -1.0


# ── does it sound the same? ─────────────────────────────────────────────────
# Sounds a Taiwan speaker and a recogniser both blur: 捲舌 / 不捲舌, ㄋ / ㄌ, ㄣ / ㄥ.
_INITIALS = (("zh", "z"), ("ch", "c"), ("sh", "s"), ("n", "l"), ("r", "l"))
_FINALS = (("ing", "in"), ("eng", "en"), ("ang", "an"))


def _syllable(pinyin: str) -> str:
    s = pinyin.lower()
    for a, b in _INITIALS:
        if s.startswith(a):
            s = b + s[len(a):]
            break
    for a, b in _FINALS:
        if s.endswith(a):
            s = s[: -len(a)] + b
            break
    return s


def _syllables(word: str) -> Optional[list[str]]:
    try:
        from pypinyin import lazy_pinyin
    except Exception:  # noqa: BLE001 - no pinyin table (voice packages not installed): learn nothing
        return None
    return [_syllable(p) for p in lazy_pinyin(word)]


def sounds_alike(a: str, b: str) -> bool:
    """Two different words that are said the same, tones and the usual blurs aside."""
    if not a or not b or a == b or len(a) != len(b):
        return False
    sa, sb = _syllables(a), _syllables(b)
    return bool(sa) and sa == sb


# ── is this sentence a correction of a heard word? ──────────────────────────
def _word_at_start(text: str, length: int) -> str:
    m = _WORD_RE.match(text)
    return m.group(0)[:length] if m and len(m.group(0)) >= length else ""


def spot(message: str, previous: str) -> Optional[tuple[str, str]]:
    """(heard, meant) when `message` corrects a word in `previous` that sounds like the
    word meant; None for anything else."""
    text = _QUOTES_RE.sub("", message or "")
    before = _QUOTES_RE.sub("", previous or "")
    if "不是" not in text or not before:
        return None
    for m in _NOT_RE.finditer(text):
        tail = text[m.end():]
        head = text[:m.start()]
        # 不是 X（，）是 Y
        for i in range(_MIN_CHARS, min(_MAX_CHARS, len(tail)) + 1):
            x = tail[:i]
            if not re.fullmatch(rf"[{_CJK}]+", x):
                break
            rest = _JOIN_RE.sub("", tail[i:])
            if rest.startswith("是"):
                y = _word_at_start(rest[1:], len(x))
                if y and x in before and sounds_alike(x, y):
                    return x, y
        # （是 / 我說）Y（，）不是 X
        head = re.sub(r"[，,、\s]+$", "", head)
        for i in range(min(_MAX_CHARS, len(tail)), _MIN_CHARS - 1, -1):
            x = tail[:i]
            if not re.fullmatch(rf"[{_CJK}]+", x) or len(head) < len(x):
                continue
            y = head[-len(x):]
            if re.fullmatch(rf"[{_CJK}]+", y) and x in before and sounds_alike(x, y):
                return x, y
    return None


# ── the store ───────────────────────────────────────────────────────────────
def learn(heard: str, meant: str) -> dict:
    items = _load()
    now = time.time()
    entry = next((d for d in items if d.get("heard") == heard and d.get("meant") == meant), None)
    if entry is None:
        # The opposite teaching is taken back by the newer one.
        items = [d for d in items if not (d.get("heard") == meant and d.get("meant") == heard)]
        entry = {"heard": heard, "meant": meant, "count": 0}
        items.append(entry)
    entry["count"] = int(entry.get("count") or 0) + 1
    entry["at"] = now
    items.sort(key=lambda d: float(d.get("at") or 0), reverse=True)
    _save(items[:MAX_WORDS])
    return dict(entry)


def listing() -> list[dict]:
    """Newest first: {heard, meant, count, at}."""
    return sorted(_load(), key=lambda d: float(d.get("at") or 0), reverse=True)


def hint_words(limit: int = HINT_WORDS) -> list[str]:
    out: list[str] = []
    for d in listing():
        word = str(d.get("meant") or "")
        if word and word not in out:
            out.append(word)
    return out[:limit]


def forget(word: str = "") -> int:
    """Forget what was learned about `word` (heard or meant); everything when empty."""
    items = _load()
    word = (word or "").strip()
    kept = [] if not word else [d for d in items if word not in (d.get("heard"), d.get("meant"))
                                and word not in str(d.get("meant") or "")]
    if len(kept) != len(items):
        _save(kept)
    return len(items) - len(kept)


# ── from a turn ─────────────────────────────────────────────────────────────
def note_correction(conversation_id: str, message: str) -> bool:
    """A turn's message: when it corrects a word heard wrong just before, keep the word
    and hold a line for this turn's reply."""
    if "不是" not in (message or "") or len(message) > 60:
        return False
    try:
        from app.db import database

        history = database.recent_messages(conversation_id, limit=6)
    except Exception:  # noqa: BLE001 - no history, nothing to compare with
        return False
    said = [str(m.get("content") or "") for m in history if m.get("role") == "user"]
    previous = next((s for s in reversed(said) if s.strip() != (message or "").strip()), "")
    found = spot(message, previous)
    if not found:
        return False
    heard, meant = found
    learn(heard, meant)
    _NOTES[conversation_id] = f"我記下了：你說的是「{meant}」，不是「{heard}」，以後聽到會照這樣寫。"
    while len(_NOTES) > 50:
        _NOTES.pop(next(iter(_NOTES)), None)
    return True


def collect(conversation_id: str) -> str:
    return _NOTES.pop(conversation_id, "")
