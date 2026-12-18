"""Speech Chunker (任務-FB §十二) — split speakable text into natural, full
sentences for the TTS queue.

Rules: split on sentence enders; merge very short fragments into the next chunk;
split an over-long sentence on commas — but NEVER inside a URL, a number (1,234)
or a name. The frontend plays chunks back-to-back with a short natural pause and
preloads the next, so playback is smooth instead of word-by-word. Pure + testable.
"""

from __future__ import annotations

import re

MIN_CHARS = 4     # tiny fragments (e.g. "好。") merge forward; real short
                  # sentences stay separate so playback isn't one long blob
MAX_CHARS = 92    # avoid choppy playback; split only genuinely long sentences
LEAD_CHARS = 8    # keep the first clause short so the first audio starts quickly
LEAD_MAX_CHARS = 24  # a lead this long saves nothing over the whole sentence

# Sentence enders (CJK + ASCII). Newlines also end a chunk.
_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;\n])")
# A comma that is NOT between two digits (so 1,234 / 1，234 stay intact).
_COMMA_SPLIT = re.compile(r"(?<=[，,、])(?!\d)")
_URL = re.compile(r"https?://\S+")


def _protect_urls(text: str) -> tuple[str, list[str]]:
    urls: list[str] = []

    def repl(m):
        urls.append(m.group(0))
        return f"\x00{len(urls) - 1}\x00"

    return _URL.sub(repl, text), urls


def _restore_urls(text: str, urls: list[str]) -> str:
    for i, u in enumerate(urls):
        text = text.replace(f"\x00{i}\x00", u)
    return text


def _split_long(sentence: str) -> list[str]:
    """Split an over-long sentence on commas, then greedily regroup up to MAX."""
    parts = [p for p in _COMMA_SPLIT.split(sentence) if p.strip()]
    out: list[str] = []
    buf = ""
    for p in parts:
        if buf and len(buf) + len(p) > MAX_CHARS:
            out.append(buf)
            buf = p
        else:
            buf += p
    if buf:
        out.append(buf)
    return out or [sentence]


def _split_lead(chunks: list[str]) -> list[str]:
    """Shorten ONLY the first chunk (split at its first comma) so time-to-first-audio is
    ~1s even when the opening sentence is long — the rest stream gaplessly behind it.
    Already-short / comma-less openings are left as-is; commas inside a url/number stay
    protected (placeholders are still in place when this runs)."""
    if not chunks or len(chunks[0]) <= LEAD_CHARS:
        return chunks
    parts = [p for p in _COMMA_SPLIT.split(chunks[0]) if p.strip()]
    if len(parts) < 2:
        return chunks
    # 「好，我查到了，明天台北…」 opens on a 2-character clause, too short to stand
    # alone, so the whole 40-character sentence was synthesised before any sound.
    # Lead with the opening clauses until they are long enough to say.
    taken = 1
    while taken < len(parts) and len("".join(parts[:taken]).strip()) < MIN_CHARS:
        taken += 1
    lead, rest = "".join(parts[:taken]).strip(), "".join(parts[taken:]).strip()
    if len(lead) > LEAD_MAX_CHARS:
        return chunks
    return ([lead, rest] if rest else [lead]) + chunks[1:]


def chunk(text: str) -> list[str]:
    """Return ordered chunks ready to feed to TTS one full clause/sentence at a
    time. Empty/whitespace input → []."""
    raw = (text or "").strip()
    if not raw:
        return []
    protected, urls = _protect_urls(raw)
    sentences = [s.strip() for s in _SENT_SPLIT.split(protected) if s.strip()]

    pieces: list[str] = []
    for s in sentences:
        if len(s) > MAX_CHARS:
            pieces.extend(_split_long(s))
        else:
            pieces.append(s)

    # Merge fragments that are too short into the following piece (or the previous
    # one if it's the last), so we never emit a 1–2 character chunk.
    merged: list[str] = []
    for p in pieces:
        if merged and len(merged[-1]) < MIN_CHARS:
            merged[-1] = (merged[-1] + p).strip()
        else:
            merged.append(p)
    if len(merged) >= 2 and len(merged[-1]) < MIN_CHARS:
        merged[-2] = (merged[-2] + merged[-1]).strip()
        merged.pop()

    merged = _split_lead(merged)
    return [_restore_urls(m, urls).strip() for m in merged if m.strip()]
