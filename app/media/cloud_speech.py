"""What is said in a video, heard by Gemini when the local Whisper engine is not here.

Owner, 2026-10-09: 「小言是否可以讀取影片內使用者講的文字幫忙上字幕？」. It could - with the
local Whisper engine, which a new install does not have, so a new user's subtitles from
speech came back 「這台電腦還沒裝語音辨識引擎」. Gemini hears audio and the free key every
user starts with can call it, so the sound is sent to it in pieces of about a minute
(timestamps drift over long audio) and it is asked for timed sentences.

What it says is checked, not trusted: times outside a piece, backwards or overlapping
are dropped or clipped; music with no one talking is an empty list, not lyrics. Gemini
gives sentences, not word times, so each character gets an even share of its sentence -
close enough to light the word being said, and said to be approximate (`approx_words`).
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
import wave
from typing import Callable, Optional

logger = logging.getLogger(__name__)

PIECE_SECONDS = 60.0
_PROMPT = ("這是一段影片的聲音（第 {a:.0f} 秒到第 {b:.0f} 秒，下面的秒數從這段的開頭算 0）。"
           "把有人說話的地方逐句聽寫成台灣繁體中文（英文照原文），回傳 JSON 陣列，只回 JSON："
           '[{{"start": 開始秒數, "end": 結束秒數, "text": "這句話", "kind": "說話 或 歌詞"}}]。'
           "每句不超過 16 個字，太長就在停頓處拆開；時間要準到 0.1 秒；"
           "背景音樂裡唱的歌詞 kind 填「歌詞」；只有音樂、歌聲或吵雜聲、沒人說話就回 []；聽不清楚的不要猜。")


def available() -> bool:
    try:
        from app.security import keystore

        return bool(keystore.get_api_key("gemini"))
    except Exception:  # noqa: BLE001
        return False


class SpendCapReached(Exception):
    """The Gemini project's monthly spending cap: nothing will be heard until it is raised."""


def _ask(wav_bytes: bytes, prompt: str) -> Optional[str]:
    import urllib.error

    from app.agent import model_router
    from app.security import keystore

    key = keystore.get_api_key("gemini")
    if not key:
        return None
    body = json.dumps({"contents": [{"role": "user", "parts": [
        {"text": prompt}, {"inline_data": {"mime_type": "audio/wav", "data": base64.b64encode(wav_bytes).decode()}}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}).encode("utf-8")
    from app.agent.providers.gemini import generate_once, spend_cap_reached

    # The same walk as the brain and the footage look: a busy model (a free key's 3.8-flash
    # held a piece for minutes, 2026-10-29), a spent day or a model the key cannot call is
    # passed for the next one, and a busy one is skipped for a while.
    try:
        data = generate_once(model_router.select_model("gemini", model_router.FAST), body, key, timeout=120)
    except urllib.error.HTTPError as exc:
        if exc.code == 429 and spend_cap_reached(str(getattr(exc, "reason", "")) or str(exc)):
            raise SpendCapReached() from None
        if exc.code in (404, 429, 500, 503):
            return None
        raise
    cand = (data.get("candidates") or [{}])[0]
    return "".join(p.get("text", "") for p in ((cand.get("content") or {}).get("parts") or []))


def _pieces(wav_path: str):
    """(start second, end second, wav bytes) pieces of a mono 16 kHz wav."""
    with wave.open(wav_path, "rb") as w:
        rate, width, channels = w.getframerate(), w.getsampwidth(), w.getnchannels()
        total = w.getnframes()
        step = int(PIECE_SECONDS * rate)
        at = 0
        while at < total:
            frames = w.readframes(min(step, total - at))
            buf = io.BytesIO()
            with wave.open(buf, "wb") as out:
                out.setnchannels(channels)
                out.setsampwidth(width)
                out.setframerate(rate)
                out.writeframes(frames)
            n = len(frames) // (width * channels)
            yield at / rate, (at + n) / rate, buf.getvalue()
            at += n
            if n == 0:
                break


def clean(answer, start: float, end: float) -> list[tuple[float, float, str]]:
    """Timed sentences that fit their piece, in order, not overlapping."""
    out: list[tuple[float, float, str]] = []
    if isinstance(answer, dict):
        answer = answer.get("segments") or answer.get("sentences") or []
    length = end - start
    for item in answer if isinstance(answer, list) else []:
        try:
            a, b = float(item.get("start")), float(item.get("end"))
        except (TypeError, ValueError, AttributeError):
            continue
        text = str(item.get("text") or "").strip()
        if "歌" in str(item.get("kind") or "") or str(item.get("kind") or "").lower() in ("lyrics", "song", "singing"):
            continue                              # a song playing in the room is not speech
        if not text or b <= a or a < 0 or a >= length:
            continue
        a, b = start + a, start + min(b, length)
        if out and a < out[-1][1]:
            a = out[-1][1]
            if b - a < 0.2:
                continue
        out.append((round(a, 2), round(b, 2), text))
    return out


HOP = 0.02                                   # voice is looked at in 20 ms steps


def voiced_frames(wav_path: str):
    """A boolean per 20 ms: is someone (or something) sounding there? Relative to the
    file's own level, so a quiet recording is read as well as a loud one."""
    import numpy as np

    with wave.open(wav_path, "rb") as w:
        rate = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    hop = max(1, int(rate * HOP))
    n = data.shape[0] // hop
    if n == 0:
        return np.zeros(0, dtype=bool)
    rms = np.sqrt((data[:n * hop].reshape(n, hop) ** 2).mean(axis=1))
    floor = float(np.percentile(rms, 20))
    loud = float(np.percentile(rms, 90))
    return rms > floor + 0.18 * max(1e-6, loud - floor)


def _snap(a: float, b: float, voiced) -> tuple[float, float]:
    """A sentence's edges moved onto where the voice really starts and stops (within
    a few tenths of a second of where it was said to)."""
    import numpy as np

    if voiced is None or len(voiced) == 0:
        return a, b
    lo, hi = max(0, int((a - 0.35) / HOP)), min(len(voiced), int((b + 0.35) / HOP) + 1)
    idx = np.flatnonzero(voiced[lo:hi])
    if idx.size == 0:
        return a, b
    start, end = float((lo + idx[0]) * HOP), float((lo + idx[-1] + 1) * HOP)
    if end - start < 0.3:
        return a, b
    return round(start, 2), round(end, 2)


_MARK = r"[，。！？、；：,.!?;:…~～]"


def _marked_tokens(text: str) -> list[str]:
    """A sentence's characters (an English word as one), each mark kept on the character
    before it, and the sentence's last character closed with a mark when it has none.
    The marks were dropped, so subtitles ran across sentences - 「呢這些都」, 「耶說要一起買」
    from 「…名字呢？」「這些都…」 - since the line breaker breaks at a mark it can see.
    Shown text drops the marks (motion_graphics._DROP); timing does not count them."""
    tokens: list[str] = []
    for t in re.findall(r"[A-Za-z0-9']+|[^\sA-Za-z0-9']", str(text or "")):
        if re.fullmatch(_MARK, t):
            if tokens:
                tokens[-1] += t
            continue
        tokens.append(t)
    if tokens and not re.search(_MARK + "$", tokens[-1]):
        # Where the recogniser ended a sentence the speaker paused; a clause mark so
        # the line breaks there without claiming the sentence is over.
        tokens[-1] += "，"
    return tokens


def punctuated(words, segments) -> list:
    """Words made before marks were kept (saved transcripts), given them again from the
    sentences they came from. Unchanged where the two do not line up."""
    out = [list(w) for w in words or []]
    if not out or any(re.search(_MARK, str(w[2])) for w in out):
        return out
    k = 0
    for _a, _b, text in sorted(segments or [], key=lambda s: float(s[0])):
        tokens = _marked_tokens(text)
        plain = [re.sub(_MARK, "", t) for t in tokens]
        if [str(w[2]) for w in out[k:k + len(tokens)]] != plain:
            return [list(w) for w in words]
        for j, t in enumerate(tokens):
            out[k + j][2] = t
        k += len(tokens)
    return out


def spread_words(segments, voiced=None) -> list[tuple[float, float, str]]:
    """Each sentence's characters (an English word as one) placed over the parts of it
    where there is voice - not shared evenly over pauses, which put the lit word ahead
    of the speaker after every breath. Without the voice, evenly."""
    import numpy as np

    words = []
    for a, b, text in segments:
        tokens = _marked_tokens(text)
        if not tokens:
            continue
        frames = None
        if voiced is not None and len(voiced):
            lo, hi = int(a / HOP), min(len(voiced), int(b / HOP) + 1)
            on = np.flatnonzero(voiced[lo:hi]) + lo
            if on.size >= len(tokens) * 3:
                frames = on
        # Each token takes time by how long it is to SAY: 「1380」 is one token and six
        # syllables. Given one character's share, 「開價」 before it flashed by in a third of
        # a second and every word after a number came up early.
        units = [_spoken_units(t) for t in tokens]
        total = sum(units)
        edges = [0.0]
        for u in units:
            edges.append(edges[-1] + u / total)
        if frames is None:
            for i, t in enumerate(tokens):
                words.append((round(a + edges[i] * (b - a), 2), round(a + edges[i + 1] * (b - a), 2), t))
            continue
        for i, t in enumerate(tokens):
            first = frames[min(frames.size - 1, int(edges[i] * frames.size))]
            last = frames[min(frames.size - 1, max(int(edges[i] * frames.size), int(edges[i + 1] * frames.size) - 1))]
            words.append((round(float(first * HOP), 2), round(float((last + 1) * HOP), 2), t))
    return words


def _spoken_units(token: str) -> float:
    """How long a token is to say, in Chinese characters: a digit is about a syllable and a
    half (13 → 十三, 1380 → 一千三百八十), three letters of an English word about one."""
    core = re.sub(_MARK, "", str(token))
    digits = sum(ch.isdigit() for ch in core)
    letters = sum(ch.isascii() and ch.isalpha() for ch in core)
    if not digits and not letters:
        return 1.0
    return max(1.0, 1.5 * digits + letters / 3.0)


def transcriber(words: bool = True, ask: Optional[Callable] = None) -> Optional[Callable[[str], dict]]:
    """A hear(wav_path) -> {"ok", "segments", "words", "approx_words", "engine"} that uses
    Gemini, or None when there is no Gemini key."""
    if ask is None and not available():
        return None
    call = ask or _ask

    def hear(wav_path: str) -> dict:
        from app.agent import language

        segments = []
        for a, b, piece in _pieces(wav_path):
            try:
                text = call(piece, _PROMPT.format(a=a, b=b))
            except SpendCapReached:
                return {"ok": False, "error": "spend_cap"}
            except Exception as exc:  # noqa: BLE001 - say it failed; never invent a transcript
                logger.info("cloud transcript failed: %s", type(exc).__name__)
                return {"ok": False, "error": f"cloud_transcribe_failed:{type(exc).__name__}"}
            if text is None:
                return {"ok": False, "error": "cloud_transcribe_unavailable"}
            m = re.search(r"[\[{].*[\]}]", text, re.DOTALL)
            try:
                answer = json.loads(m.group(0) if m else text)
            except ValueError:
                return {"ok": False, "error": "cloud_transcribe_unreadable"}
            segments += [(s, e, language.to_zh_hant(t)) for s, e, t in clean(answer, a, b)]
        try:
            voiced = voiced_frames(wav_path)
        except Exception:  # noqa: BLE001 - even spreading instead
            voiced = None
        segments = [(*_snap(s, e, voiced), t) for s, e, t in segments]
        # Snapping can reach into the next sentence's voice: each ends where the next begins.
        segments.sort(key=lambda x: x[0])
        segments = [(s, min(e, segments[i + 1][0] - 0.05) if i + 1 < len(segments) else e, t)
                    for i, (s, e, t) in enumerate(segments)]
        segments = [(float(s), float(e), t) for s, e, t in segments if e - s > 0.2]
        return {"ok": True, "segments": segments, "words": spread_words(segments, voiced) if words else [],
                "approx_words": True, "engine": "gemini"}

    return hear
