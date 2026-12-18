"""What is said in a video, word by word, for editing by content.

This is how an editor cuts talk: read the transcript, keep the lines that matter,
drop the 「嗯」「呃」, the long pauses and the false starts. Each word carries its
own time, so a cut lands between words, not inside one; the transcript is kept
per file (until the file changes) so asking twice does not transcribe twice.

The words come from the local Whisper engine (whisper_bridge), nothing uploaded; on a
computer without it (every new install) the sound is heard by Gemini instead
(app/media/cloud_speech.py), so subtitles from speech work with the free key too.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Callable, Optional

# Sounds that carry no words. Deliberately short: 「然後」「就是」 are often real speech.
FILLERS = {"嗯", "嗯嗯", "呃", "呃呃", "啊", "欸", "唉", "um", "uh", "er", "ah", "hmm", "mm"}
_PUNCT = re.compile(r"[\s，。！？、；：,.!?;:…~～\-]+")


def _cache_file(path: Path) -> Path:
    from app import paths

    st = path.stat()
    key = hashlib.sha1(f"{path.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8")).hexdigest()[:20]
    folder = paths.DATA_ROOT / "video_transcripts"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{key}.json"


def speech_wav(path: Path, out_wav: Path) -> float:
    """The file's sound as mono 16 kHz WAV; returns its length in seconds (0 if silent)."""
    import wave

    import numpy as np

    from app.media.video_editor import SAMPLE_RATE, _audio_chunks

    total = 0
    with wave.open(str(out_wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16_000)
        for pcm in _audio_chunks(path):
            mono = pcm.mean(axis=0)
            idx = np.arange(0, mono.shape[0], SAMPLE_RATE / 16_000)
            down = np.interp(idx, np.arange(mono.shape[0]), mono)
            w.writeframes((np.clip(down, -1, 1) * 32767).astype("<i2").tobytes())
            total += down.shape[0]
    return total / 16_000


def default_transcriber(words: bool = True) -> Optional[Callable[[str], dict]]:
    """Local Whisper (with word times when asked); without it Gemini (cloud_speech, word
    times shared out evenly); None when neither is there."""
    from app.voice.stt import whisper_bridge

    if not whisper_bridge.engine_available():
        from app.media import cloud_speech

        return cloud_speech.transcriber(words=words)

    def hear(wav_path: str) -> dict:
        from app.agent import language

        heard = whisper_bridge.transcribe_segments(wav_path, timeout=3600.0, words=words)
        if not heard.get("ok"):
            return {"ok": False, "error": heard.get("error") or "transcribe_failed"}
        return {"ok": True,
                "segments": [(s, e, language.to_zh_hant(t)) for s, e, t in heard.get("segments") or []],
                "words": hant_words(heard.get("words") or [])}

    return hear


def hant_words(words) -> list:
    """Words in Taiwan Traditional, converted TOGETHER and split back by length.

    One at a time, a word has no context: 「台」 alone came back 「臺」 and the
    subtitles read 「臺南」 where the speaker's own sentence said 台南."""
    from app.agent import language

    words = [(s, e, str(w)) for s, e, w in words or []]
    joined = "".join(w for _s, _e, w in words)
    converted = language.to_zh_hant(joined)
    if len(converted) != len(joined):
        return [(s, e, language.to_zh_hant(w)) for s, e, w in words]
    out, at = [], 0
    for s, e, w in words:
        out.append((s, e, converted[at:at + len(w)]))
        at += len(w)
    return out


def cached(path: Path) -> Optional[dict]:
    """The transcript already made for this file (unchanged since), else None."""
    cache = _cache_file(Path(path))
    if not cache.exists():
        return None
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
    except ValueError:
        return None
    data["cached"] = True
    if data.get("approx_words") and data.get("words"):
        # Heard by Gemini before its sentences' marks were kept on the words.
        from app.media import cloud_speech

        data["words"] = cloud_speech.punctuated(data["words"], data.get("segments") or [])
    return data


def remember(path: Path, words: list, duration: float, engine: str,
             burned_captions: Optional[bool] = None) -> None:
    """Keep what a file is known to say (a film 小言 narrated itself) as its transcript,
    so nothing has to hear it again."""
    from app.media import video_production

    words = [list(w) for w in words or []]
    if not words:
        return
    data = {"ok": True, "duration": round(float(duration), 2),
            "segments": [list(s) for s in video_production.sentences_of(words)],
            "words": words, "engine": engine}
    if burned_captions is not None:
        data["burned_captions"] = bool(burned_captions)
    try:
        _cache_file(Path(path)).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def known_words(path: Path) -> Optional[list]:
    """The words already heard in this file, or None (not heard yet, or no word times)."""
    data = cached(path)
    if not data or not data.get("ok"):
        return None
    words = data.get("words") or []
    return words if words or not data.get("segments") else None


def transcript(path: Path, transcriber: Optional[Callable[[str], dict]] = None) -> dict:
    """{"ok", "duration", "segments": [(s,e,text)], "words": [(s,e,word)]} for a video."""
    import tempfile

    path = Path(path)
    known = cached(path)
    if known is not None:
        return known
    cache = _cache_file(path)
    hear = transcriber or default_transcriber()
    if hear is None:
        return {"ok": False, "error": "whisper_engine_not_installed"}
    with tempfile.TemporaryDirectory(prefix="xiaoyan_words_") as tmp:
        wav = Path(tmp) / "speech.wav"
        duration = speech_wav(path, wav)
        if duration <= 0:
            return {"ok": False, "error": "no_sound"}
        heard = hear(str(wav))
    if isinstance(heard, (list, tuple)):          # an engine that gives sentences only
        heard = {"ok": True, "segments": list(heard), "words": []}
    if not heard.get("ok"):
        return {"ok": False, "error": heard.get("error") or "transcribe_failed"}
    data = {"ok": True, "duration": round(duration, 2),
            "segments": [list(s) for s in heard.get("segments") or []],
            "words": [list(w) for w in heard.get("words") or []]}
    if heard.get("approx_words"):
        data["approx_words"] = True               # word times shared out, not heard
        data["engine"] = heard.get("engine") or "cloud"
    cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def is_filler(word: str) -> bool:
    return _PUNCT.sub("", str(word or "")).lower() in FILLERS


def pauses(words, *, min_gap: float = 0.8, duration: Optional[float] = None,
           begin: float = 0.0) -> list[tuple[float, float]]:
    """Silences between words longer than `min_gap` (and at the start and end)."""
    out = []
    last = begin
    for s, e, _w in words or []:
        if s - last >= min_gap:
            out.append((round(last, 2), round(s, 2)))
        last = max(last, e)
    if duration is not None and duration - last >= min_gap:
        out.append((round(last, 2), round(duration, 2)))
    return out


def keep_ranges(words, *, start: float = 0.0, end: Optional[float] = None,
                max_pause: float = 0.6, drop_fillers: bool = True,
                pad: float = 0.12) -> list[tuple[float, float]]:
    """The stretches to keep inside [start, end]: speech, each word padded a little,
    with fillers dropped and any pause longer than `max_pause` closed up."""
    spoken = [(float(s), float(e)) for s, e, w in words or []
              if float(e) > start and (end is None or float(s) < end)
              and not (drop_fillers and is_filler(w))]
    if not spoken:
        return []
    ranges: list[list[float]] = []
    for s, e in spoken:
        s, e = max(start, s - pad), (e + pad if end is None else min(end, e + pad))
        if ranges and s - ranges[-1][1] <= max_pause:
            ranges[-1][1] = max(ranges[-1][1], e)
        else:
            ranges.append([s, e])
    return [(round(s, 2), round(e, 2)) for s, e in ranges if e - s >= 0.25]


def _bigrams(text: str) -> set:
    t = _PUNCT.sub("", str(text or "")).lower()
    return {t[i:i + 2] for i in range(len(t) - 1)} or ({t} if t else set())


def retakes(segments, *, similar: float = 0.6, within: float = 20.0) -> list[dict]:
    """Lines said again soon after (a false start, then the take that worked).

    The earlier one is the likely discard; the model decides, this only points."""
    out = []
    segs = list(segments or [])
    for i, (s, e, text) in enumerate(segs):
        mine = _bigrams(text)
        if len(mine) < 3:
            continue
        for s2, e2, text2 in segs[i + 1:i + 4]:
            if float(s2) - float(e) > within:
                break
            theirs = _bigrams(text2)
            if theirs and len(mine & theirs) / min(len(mine), len(theirs)) >= similar:
                out.append({"start": float(s), "end": float(e), "text": text,
                            "again_at": float(s2)})
                break
    return out


def as_text(data: dict, *, limit_chars: int = 6000) -> str:
    """The transcript as timed lines a model can read and cut from."""
    lines = []
    # Numbered so 「刪掉第 3 句」 means one sentence (video_edit cut_sentences).
    for n, (s, e, text) in enumerate(data.get("segments") or [], start=1):
        lines.append(f"{n}. [{_clock(s)}–{_clock(e)}] {text}")
    out = "\n".join(lines)
    return out if len(out) <= limit_chars else out[:limit_chars] + "\n…（後面還有）"


def _clock(t: float) -> str:
    t = max(0.0, float(t))
    return f"{int(t // 60):02d}:{t % 60:04.1f}"
