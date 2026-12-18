"""A video in another language: translated subtitles and a dubbed voice.

Owner, 2026-10-20: after comparing 小言 with Filmora / Fika Clip, 「四項都做」 - one of
them was translating a video and dubbing it into other languages. What is said is
heard once (video_transcript, cached), the timed sentences are translated together by
the language model so they read as one piece (names kept, subtitle-length lines), and
each line is kept beside its sentence's times. The dub is spoken by Microsoft's free
neural voices (edge-tts, already a requirement for 小言's own voice) - every language
here has one, so a free key can dub too. A line longer than its sentence's room is
sped up (atempo, no chipmunk voice) up to 1.5x; past that it runs on and is counted.
The original sound stays under the dub at a low level, so music and the room are not
lost.

Translations are kept on disk per transcript + language, so a re-made film reads the
same; nothing is invented when the model gives a different number of lines.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Optional

PROMPT_VERSION = "2026-10-20"
SAMPLE_RATE = 48000
MAX_SPEEDUP = 1.5
UNDER_DUB = 0.15            # the original sound's level while the dub speaks

# Name shown to the owner -> (language for the model, female voice, male voice)
LANGUAGES: dict[str, tuple[str, str, str]] = {
    "英文": ("English", "en-US-JennyNeural", "en-US-GuyNeural"),
    "日文": ("Japanese", "ja-JP-NanamiNeural", "ja-JP-KeitaNeural"),
    "韓文": ("Korean", "ko-KR-SunHiNeural", "ko-KR-InJoonNeural"),
    "越南文": ("Vietnamese", "vi-VN-HoaiMyNeural", "vi-VN-NamMinhNeural"),
    "泰文": ("Thai", "th-TH-PremwadeeNeural", "th-TH-NiwatNeural"),
    "印尼文": ("Indonesian", "id-ID-GadisNeural", "id-ID-ArdiNeural"),
    "馬來文": ("Malay", "ms-MY-YasminNeural", "ms-MY-OsmanNeural"),
    "菲律賓文": ("Filipino", "fil-PH-BlessicaNeural", "fil-PH-AngeloNeural"),
    "西班牙文": ("Spanish", "es-ES-ElviraNeural", "es-ES-AlvaroNeural"),
    "法文": ("French", "fr-FR-DeniseNeural", "fr-FR-HenriNeural"),
    "德文": ("German", "de-DE-KatjaNeural", "de-DE-ConradNeural"),
    "繁體中文": ("Traditional Chinese as used in Taiwan", "zh-TW-HsiaoChenNeural", "zh-TW-YunJheNeural"),
    "簡體中文": ("Simplified Chinese", "zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural"),
    "粵語": ("Cantonese, written in Traditional Chinese characters", "zh-HK-HiuMaanNeural",
             "zh-HK-WanLungNeural"),
}
_ALIASES = {
    "英語": "英文", "english": "英文", "en": "英文", "美語": "英文",
    "日語": "日文", "japanese": "日文", "ja": "日文",
    "韓語": "韓文", "korean": "韓文", "ko": "韓文",
    "越南語": "越南文", "vietnamese": "越南文", "泰語": "泰文", "thai": "泰文",
    "印尼語": "印尼文", "indonesian": "印尼文", "馬來語": "馬來文", "malay": "馬來文",
    "菲律賓語": "菲律賓文", "他加祿語": "菲律賓文", "filipino": "菲律賓文",
    "西班牙語": "西班牙文", "spanish": "西班牙文", "法語": "法文", "french": "法文",
    "德語": "德文", "german": "德文",
    "中文": "繁體中文", "繁中": "繁體中文", "國語": "繁體中文", "華語": "繁體中文", "chinese": "繁體中文",
    "簡中": "簡體中文", "簡體": "簡體中文", "廣東話": "粵語", "cantonese": "粵語",
}

_PROMPT = """把下面這支影片的逐字稿翻成{lang}，當成影片字幕和配音稿用。只回 JSON：
{{"lines":["第1句的翻譯","第2句的翻譯",…]}}
規則：
- 一句對一句，總共剛好 {n} 句，順序不變，不要合併、不要拆開、不要省略
- 口語自然，像當地人講話；人名、店名、地名保留原文或用通行譯名
- 每句盡量精簡（配音要在原本那句的時間內講完），意思不能少
- 只翻譯，不加說明、不加編號
逐字稿：
{lines}"""


def language(name: str) -> Optional[str]:
    """The supported language a name means (「英語」→「英文」), or None."""
    raw = str(name or "").strip()
    if raw in LANGUAGES:
        return raw
    low = raw.lower().replace("字幕", "").replace("配音", "").strip()
    if low in LANGUAGES:
        return low
    return _ALIASES.get(low)


def supported() -> str:
    return "、".join(LANGUAGES)


def _disk(key: str) -> Path:
    from app import paths

    folder = paths.DATA_ROOT / "video_translations"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{key}.json"


def _ask_model(prompt: str) -> Optional[str]:
    from app.media import speech_mistakes

    return speech_mistakes._ask_model(prompt)


def translate(segments, lang: str, *, ask: Optional[Callable[[str], Optional[str]]] = None
              ) -> Optional[list[str]]:
    """One translated line per sentence, or None (no key, no answer, or the answer did
    not have one line per sentence - never padded or guessed)."""
    segs = [(float(s), float(e), str(t)) for s, e, t in segments or [] if str(t).strip()]
    if not segs or lang not in LANGUAGES:
        return None
    raw = json.dumps([PROMPT_VERSION, lang] + [[round(s, 2), round(e, 2), t] for s, e, t in segs],
                     ensure_ascii=False)
    key = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]
    if ask is None:
        try:
            kept = json.loads(_disk(key).read_text(encoding="utf-8"))
            if isinstance(kept, list) and len(kept) == len(segs):
                return [str(x) for x in kept]
        except (OSError, ValueError):
            pass
    prompt = _PROMPT.format(lang=LANGUAGES[lang][0], n=len(segs),
                            lines="\n".join(f"{i}. {t}" for i, (_s, _e, t) in enumerate(segs, start=1)))
    try:
        text = (ask or _ask_model)(prompt)
    except Exception:  # noqa: BLE001 - no translation is said, never made up
        return None
    try:
        lines = json.loads(text or "").get("lines")
    except (ValueError, AttributeError):
        return None
    if not isinstance(lines, list) or len(lines) != len(segs) or not all(str(x).strip() for x in lines):
        return None
    lines = [str(x).strip() for x in lines]
    if ask is None:
        try:
            _disk(key).write_text(json.dumps(lines, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    return lines


def srt(segments, lines: list[str]) -> str:
    """The translation as an .srt file (YouTube and every editor take it)."""
    def stamp(t: float) -> str:
        ms = int(round(max(0.0, t) * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    out = []
    for i, ((s, e, _t), line) in enumerate(zip(segments, lines), start=1):
        out.append(f"{i}\n{stamp(float(s))} --> {stamp(float(e))}\n{line}\n")
    return "\n".join(out)


def _trimmed(mono):
    """The voice without the silence the service puts before and after it (~0.3-0.4 s
    each side, measured 2026-10-21): it made 「マジで？」 count 1.9 s and seven of fifteen
    lines look too long for their sentence."""
    import numpy as np

    if mono is None or not mono.size:
        return mono
    loud = np.flatnonzero(np.abs(mono) > 0.01)
    if not loud.size:
        return mono
    keep = int(0.03 * SAMPLE_RATE)
    return mono[max(0, loud[0] - keep): min(mono.size, loud[-1] + keep)]


def speak(text: str, voice: str):
    """Mono float32 at 48 kHz of `text` in `voice`, or None when the voice service did
    not answer."""
    import asyncio
    import os
    import tempfile

    import av
    import numpy as np

    try:
        import edge_tts
    except ImportError:
        return None
    fd, tmp = tempfile.mkstemp(suffix=".mp3")
    os.close(fd)
    try:
        asyncio.run(edge_tts.Communicate(text, voice).save(tmp))
        chunks = []
        with av.open(tmp) as box:
            resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
            for frame in box.decode(audio=0):
                for out in resampler.resample(frame):
                    chunks.append(out.to_ndarray().reshape(-1))
        return _trimmed(np.concatenate(chunks).astype("float32")) if chunks else None
    except Exception:  # noqa: BLE001 - a voice that did not come back is reported, not faked
        return None
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _faster(mono, factor: float):
    """The same words said `factor` times faster, same pitch."""
    import numpy as np

    from app.media import video_editor as ve

    if factor <= 1.001:
        return mono
    tempo = ve._Tempo(factor)
    pcm = np.stack([mono, mono]).astype("float32")
    parts = tempo.feed(pcm) + tempo.close()
    parts = [p for p in parts if getattr(p, "size", 0)]
    return np.concatenate(parts, axis=1)[0] if parts else mono


_SHORTEN_PROMPT = """下面幾句{lang}是影片配音稿，配成語音後比原本那句話的時間長，講不完。
請把每一句改短，讓它在括號裡的秒數內講得完，意思和語氣不變、人名地名保留。只回 JSON：
{{"lines":["第1句改短後","第2句改短後",…]}}，總共剛好 {n} 句，順序不變。
{lines}"""


def _rooms(segments, duration: Optional[float]) -> list[float]:
    """Seconds each line may take: until the next sentence starts (the last one: to the end)."""
    segs = [(float(s), float(e)) for s, e, _t in segments]
    end = float(duration or (segs[-1][1] if segs else 0.0))
    return [max(0.3, (segs[i + 1][0] if i + 1 < len(segs) else max(end, e)) - s)
            for i, (s, e) in enumerate(segs)]


def shorten(lines: list[str], seconds: list[float], lang: str, *,
            ask: Optional[Callable[[str], Optional[str]]] = None) -> Optional[list[str]]:
    """The same lines said shorter, each to fit its seconds; None when the model gave
    nothing usable (the long lines are then sped up as before, never cut)."""
    if not lines:
        return []
    prompt = _SHORTEN_PROMPT.format(
        lang=LANGUAGES.get(lang, (lang,))[0], n=len(lines),
        lines="\n".join(f"{i}.（最多 {sec:.1f} 秒）{line}" for i, (line, sec) in enumerate(zip(lines, seconds), 1)))
    try:
        text = (ask or _ask_model)(prompt)
        out = json.loads(text or "").get("lines")
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(out, list) or len(out) != len(lines):
        return None
    return [str(x).strip() for x in out]


def voice_lines(segments, lines: list[str], voice: str, lang: str, *,
                duration: Optional[float] = None,
                say: Optional[Callable[[str, str], Any]] = None,
                ask: Optional[Callable[[str], Optional[str]]] = None,
                progress: Optional[Callable[[str], None]] = None) -> dict:
    """Every line spoken, and a line that would not fit its sentence's time even at
    1.5x said shorter first (owner, 2026-10-20: a long translation ran over the next
    sentence). One question to the model for all of them; a shorter line replaces the
    long one only when its voice really is shorter. Returns {"lines", "voices",
    "shortened"} - the subtitles use the same lines as the voice."""
    say = say or speak
    lines = list(lines)
    voices = []
    for i, line in enumerate(lines):
        if progress:
            progress(f"配音 {i + 1}/{len(lines)} 句")
        voices.append(say(line, voice))
    rooms = _rooms(segments, duration)
    long = [i for i, v in enumerate(voices)
            if v is not None and getattr(v, "size", 0)
            and v.size / SAMPLE_RATE > rooms[i] * 0.97 * MAX_SPEEDUP]
    shortened = 0
    if long:
        if progress:
            progress(f"有 {len(long)} 句太長，請 AI 改短")
        better = shorten([lines[i] for i in long], [rooms[i] * 0.97 * MAX_SPEEDUP for i in long], lang, ask=ask)
        for i, text in zip(long, better or []):
            if not text or len(text) >= len(lines[i]):
                continue
            again = say(text, voice)
            if again is not None and getattr(again, "size", 0) and again.size < voices[i].size:
                lines[i], voices[i] = text, again
                shortened += 1
    return {"lines": lines, "voices": voices, "shortened": shortened}


def dub_track(path: Path, segments, lines: list[str], voice: str, *,
              duration: Optional[float] = None,
              say: Optional[Callable[[str, str], Any]] = None,
              voices: Optional[list] = None,
              progress: Optional[Callable[[str], None]] = None) -> dict:
    """The film's new sound: the original kept low under each dubbed line.

    Returns {"audio": (2, N) float32, "spoken", "faster", "ran_over", "missing"}."""
    import numpy as np

    from app.media import video_editor as ve

    say = say or speak
    original = [c for c in ve._audio_chunks(path)]
    base = np.concatenate(original, axis=1) if original else np.zeros((2, 0), dtype="float32")
    length = int(round((duration or 0.0) * SAMPLE_RATE)) or base.shape[1]
    if base.shape[1] < length:
        base = np.pad(base, ((0, 0), (0, length - base.shape[1])))
    base = base[:, :length].astype("float32")
    gain = np.ones(length, dtype="float32")
    dub = np.zeros(length, dtype="float32")
    segs = [(float(s), float(e), str(t)) for s, e, t in segments]
    faster = ran_over = missing = spoken = 0
    ramp = int(0.08 * SAMPLE_RATE)
    for i, ((s, _e, _t), line) in enumerate(zip(segs, lines)):
        if voices is not None:
            mono = voices[i] if i < len(voices) else None
        else:
            if progress:
                progress(f"配音 {i + 1}/{len(segs)} 句")
            mono = say(line, voice)
        if mono is None or not getattr(mono, "size", 0):
            missing += 1
            continue
        room_end = segs[i + 1][0] if i + 1 < len(segs) else length / SAMPLE_RATE
        room = max(0.3, room_end - s)
        need = mono.size / SAMPLE_RATE
        if need > room * 0.97:
            factor = min(MAX_SPEEDUP, need / (room * 0.97))
            mono = _faster(mono, factor)
            faster += 1
            if mono.size / SAMPLE_RATE > room + 0.05:
                ran_over += 1
        a = int(s * SAMPLE_RATE)
        b = min(length, a + mono.size)
        if b <= a:
            continue
        dub[a:b] += mono[: b - a]
        lo, hi = max(0, a - ramp), min(length, b + ramp)
        gain[lo:hi] = np.minimum(gain[lo:hi], UNDER_DUB)
        spoken += 1
    # Soft edges on the level changes so the room does not click in and out.
    kernel = np.ones(ramp, dtype="float32") / ramp
    gain = np.convolve(gain, kernel, mode="same").astype("float32")
    mixed = base * gain + np.stack([dub, dub]) * 0.95
    peak = float(np.abs(mixed).max()) if mixed.size else 0.0
    if peak > 0.98:
        mixed *= 0.98 / peak
    return {"audio": mixed.astype("float32"), "spoken": spoken, "faster": faster,
            "ran_over": ran_over, "missing": missing}


def with_sound(video: Path, audio, out: Path) -> Path:
    """`video`'s pictures (copied, not re-encoded) with `audio` (2, N) as its sound."""
    import av
    import numpy as np

    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(video)) as src, av.open(str(out), "w") as dst:
        vin = next(s for s in src.streams if s.type == "video")
        vout = dst.add_stream_from_template(vin)
        aout = dst.add_stream("aac", rate=SAMPLE_RATE, layout="stereo")
        for packet in src.demux(vin):
            if packet.dts is None:
                continue
            packet.stream = vout
            dst.mux(packet)
        pos, step = 0, 1024
        data = np.ascontiguousarray(audio.astype("float32"))
        while pos < data.shape[1]:
            piece = np.ascontiguousarray(data[:, pos:pos + step])
            frame = av.AudioFrame.from_ndarray(piece, format="fltp", layout="stereo")
            frame.sample_rate, frame.pts = SAMPLE_RATE, pos
            for packet in aout.encode(frame):
                dst.mux(packet)
            pos += step
        for packet in aout.encode():
            dst.mux(packet)
    return out
