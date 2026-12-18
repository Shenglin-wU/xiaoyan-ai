"""How fast this person talks, learned from their own sentences.

Owner, 2026-11-11: 「有的人講話快有的講話慢有辦法適應嗎？」. The listening loop closed a
sentence after the same 0.45 s of quiet for everyone. A quick talker waited through a
pause much longer than any of their own; a slow one, who stops for more than that
between two halves of one sentence, was cut in two at every such stop.

Two things are learned, both from the owner's own accepted sentences and nothing else:

  * the RATE - spoken units (a Chinese character, an English word's syllables) per
    second of the saying itself: first sound to last, without the pauses taken on the
    way (counted with them, a longer wait let more pauses in, which read as a slower
    talker, which lengthened the wait again). Someone who says seven a second pauses
    more briefly than someone who says three, and the waits follow: usual rate / theirs.
    A rate within a fifth of the usual one changes nothing: the usual rate is a
    reference, not a measurement of anybody;
  * being CUT SHORT - a sentence that was closed and whose speaker went straight on.
    Each time, the waits stretch a little; each sentence that closes cleanly lets the
    stretch go again.

`scale()` is the one number the loop reads: 1.0 for the usual pace (and until eight
sentences have been heard), down to 0.7 for the quickest, up to 1.6 for the slowest. It
multiplies how long a pause closes a sentence and when the early recognition leaves.

Kept in this computer's data folder as numbers only - no words, no audio. The orb
learns it and the server shows and forgets it: two processes, so the file is read again
whenever it has changed, and forgetting writes an empty record rather than removing the
file (a file that is gone looks, to the process that still remembers, like one it has
yet to write).
"""

from __future__ import annotations

import json
import re
import statistics
import threading
import time
from pathlib import Path
from typing import Optional

from app import paths

USUAL_RATE = 4.5                 # spoken units a second, ordinary conversational Mandarin
SAME_AS_USUAL = (0.8, 1.25)      # usual / theirs inside this: the usual waits
MIN_SCALE, MAX_SCALE = 0.7, 1.6
MIN_SENTENCES = 8                # fewer than this says nothing about a person
KEEP = 40                        # the newest sentences: a pace can change
MIN_UNITS, MIN_SPAN_S = 5, 0.8   # a word or two is no measure of a rate
RATE_FLOOR, RATE_CEILING = 1.5, 10.0     # outside this the timing was not a sentence's
STRETCH_STEP, STRETCH_MAX, STRETCH_EASE = 1.08, 1.5, 0.97

_LOCK = threading.RLock()
_STATE: dict = {"stamp": None, "rates": [], "stretch": 1.0}
_WORD_RE = re.compile(r"[A-Za-z]+|\d|[一-鿿]")


def _path() -> Path:
    return paths.DATA_ROOT / "voice" / "pace.json"


def _stamp() -> Optional[tuple]:
    try:
        st = _path().stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return ()                # no file: an empty record


def _load() -> dict:
    """The record as it is on disk now. Read again whenever the file has changed since
    this process last read or wrote it (the other process learned, or forgot)."""
    with _LOCK:
        stamp = _stamp()
        if _STATE["stamp"] is not None and stamp == _STATE["stamp"]:
            return _STATE
        rates, stretch = [], 1.0
        if stamp:
            try:
                data = json.loads(_path().read_text(encoding="utf-8"))
                rates = [float(r) for r in data.get("rates") or []
                         if RATE_FLOOR <= float(r) <= RATE_CEILING][-KEEP:]
                stretch = min(STRETCH_MAX, max(1.0, float(data.get("stretch") or 1.0)))
            except (OSError, ValueError, TypeError, AttributeError):
                rates, stretch = [], 1.0
        _STATE.update(stamp=stamp, rates=rates, stretch=stretch)
        return _STATE


def _save() -> None:
    from app.files import atomic

    with _LOCK:
        body = json.dumps({"rates": [round(r, 2) for r in _STATE["rates"]],
                           "stretch": round(_STATE["stretch"], 3), "updated": int(time.time())})
        try:
            atomic.write_text(_path(), body)
        except OSError:
            return
        _STATE["stamp"] = _stamp()


def units(text: str) -> int:
    """How many beats it takes to say `text`: a Chinese character or a digit is one, an
    English word about one for every three letters (「YouTube」 two), a short word in
    capitals its letters (「PDF」 three)."""
    total = 0
    for token in _WORD_RE.findall(str(text or "")):
        if token.isascii() and token.isalpha():
            total += len(token) if (token.isupper() and len(token) <= 3) else max(1, round(len(token) / 3))
        else:
            total += 1
    return total


def note_sentence(text: str, span_s: float) -> Optional[float]:
    """One accepted sentence of the owner's: what was said and how long the saying took.
    Returns the rate kept, or None when it was no measure of one."""
    said = units(text)
    try:
        span = float(span_s or 0.0)
    except (TypeError, ValueError):
        return None
    if said < MIN_UNITS or span < MIN_SPAN_S:
        return None
    rate = said / span
    if not RATE_FLOOR <= rate <= RATE_CEILING:
        return None
    with _LOCK:
        state = _load()
        state["rates"] = (state["rates"] + [rate])[-KEEP:]
        _save()
    return rate


def note_cut_short() -> None:
    """The owner's sentence was closed and they went straight on."""
    with _LOCK:
        state = _load()
        state["stretch"] = min(STRETCH_MAX, state["stretch"] * STRETCH_STEP)
        _save()


def note_clean() -> None:
    """The owner's sentence closed where it ended - however short it was: the stretch
    eases back. (It eased only on long sentences, so someone who mostly says 「暫停」
    and 「下一首」 kept a stretch for good.)"""
    with _LOCK:
        state = _load()
        if state["stretch"] <= 1.0:
            return
        state["stretch"] = max(1.0, state["stretch"] * STRETCH_EASE)
        _save()


def rate() -> Optional[float]:
    """The owner's usual rate, or None while too few sentences have been heard."""
    with _LOCK:
        rates = list(_load()["rates"])
    return statistics.median(rates) if len(rates) >= MIN_SENTENCES else None


def scale() -> float:
    """What the listening loop's waits are multiplied by for this person."""
    usual = rate()
    with _LOCK:
        stretch = _load()["stretch"]
    base = (USUAL_RATE / usual) if usual else 1.0
    if SAME_AS_USUAL[0] < base < SAME_AS_USUAL[1]:
        base = 1.0
    return round(min(MAX_SCALE, max(MIN_SCALE, base * stretch)), 3)


def describe(hang_s: float = 0.45) -> str:
    """In words, for 「你學到了什麼」; "" while nothing has been learned."""
    usual = rate()
    if usual is None:
        return ""
    now = scale()
    pace = "偏快" if now <= 0.88 else "偏慢" if now >= 1.15 else "一般"
    return (f"你講話的速度{pace}（大約每秒 {usual:.1f} 個字），所以我等你停頓 {hang_s * now:.2f} 秒才當作一句講完"
            f"（一般是 {hang_s:.2f} 秒）。")


def forget() -> bool:
    """Back to the usual pace, in every process. True when there was something to forget."""
    with _LOCK:
        state = _load()
        had = bool(state["rates"]) or state["stretch"] > 1.0
        state.update(rates=[], stretch=1.0)
        if had or state["stamp"]:
            _save()
    return had


def reset_for_tests() -> None:
    with _LOCK:
        _STATE.update(stamp=None, rates=[], stretch=1.0)
