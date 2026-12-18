"""A picture of a stretch of video: frames, the sound's waveform, and the words.

An editor scrubs the timeline to see where to cut; a model cannot scrub, but it can
look at one image. Frames across the top, the waveform under them (silence is
visible as a flat line, a click as a spike), the spoken words at their times, and a
time ruler - so a cut point can be checked or chosen by eye.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

WIDTH = 1600
FRAMES = 8


def _frames_at(path: Path, times: list[float], size: tuple[int, int], turn: int) -> list:
    """One picture at (or just after) each time; None where the video has none."""
    import av
    from PIL import Image

    out = []
    with av.open(str(path)) as box:
        video = next((s for s in box.streams if s.type == "video"), None)
        if video is None:
            return [None] * len(times)
        for t in times:
            got = None
            try:
                box.seek(int(max(0.0, t - 0.5) / video.time_base), stream=video)
                for frame in box.decode(video):
                    if frame.pts is not None and float(frame.pts * video.time_base) >= t - 0.04:
                        got = frame.to_image()
                        break
            except Exception:  # noqa: BLE001 - a missing frame is drawn as a gap, not a failure
                got = None
            if got is not None and turn:
                got = got.rotate(-turn, expand=True)
            if got is not None:
                got.thumbnail(size, Image.BILINEAR)
            out.append(got)
    return out


def _envelope(path: Path, start: float, end: float, columns: int):
    """(low, high) of the sound per pixel column, mono, -1..1; None if silent/no sound."""
    import numpy as np

    from app.media.video_editor import _audio_chunks

    parts = [pcm.mean(axis=0) for pcm in _audio_chunks(path, start, end)]
    if not parts:
        return None
    mono = np.concatenate(parts)
    if mono.size < columns:
        return None
    usable = mono[: mono.size // columns * columns].reshape(columns, -1)
    return usable.min(axis=1), usable.max(axis=1)


def draw(path: Path, out_path: Path, *, start: float = 0.0, end: Optional[float] = None,
         words=None) -> dict:
    """Write the timeline PNG; returns what it shows."""
    from PIL import Image, ImageDraw

    from app.media.video_editor import _font, probe

    info = probe(path)
    duration = float(info.get("duration") or 0)
    if duration <= 0:
        raise ValueError("no_duration")
    start = max(0.0, min(float(start), duration))
    # Up to 10 minutes in one picture; past that the words cannot be read anyway.
    end = min(duration, float(end), start + 600.0) if end is not None else min(duration, start + 60.0)
    if end - start < 0.5:
        raise ValueError("too_short")
    span = end - start

    strip_h, wave_h, word_h, ruler_h = 180, 140, 120, 36
    pad = 20
    inner = WIDTH - 2 * pad
    canvas = Image.new("RGB", (WIDTH, strip_h + wave_h + word_h + ruler_h + 3 * pad), (24, 26, 32))
    d = ImageDraw.Draw(canvas)
    font, small = _font(18), _font(15)

    def x_of(t: float) -> float:
        return pad + (t - start) / span * inner

    # frames
    cell = inner // FRAMES
    times = [start + span * (i + 0.5) / FRAMES for i in range(FRAMES)]
    for i, img in enumerate(_frames_at(path, times, (cell - 6, strip_h - 26), int(info.get("turn") or 0))):
        x = pad + i * cell
        if img is not None:
            canvas.paste(img, (x + (cell - img.width) // 2, pad + (strip_h - 26 - img.height) // 2))
        d.text((x + 4, pad + strip_h - 22), _clock(times[i]), font=small, fill=(200, 200, 210))

    # waveform
    top = pad + strip_h + pad // 2
    mid = top + wave_h / 2
    d.rectangle((pad, top, pad + inner, top + wave_h), fill=(32, 35, 44))
    env = _envelope(path, start, end, inner) if info.get("has_audio") else None
    if env is not None:
        lo, hi = env
        for c in range(inner):
            d.line((pad + c, mid - hi[c] * wave_h / 2, pad + c, mid - lo[c] * wave_h / 2), fill=(90, 180, 255))
    else:
        d.text((pad + 8, top + 8), "（沒有聲音）", font=font, fill=(160, 160, 170))

    # words
    wtop = top + wave_h + pad // 2
    shown = [(float(s), float(e), str(w).strip()) for s, e, w in words or []
             if float(e) > start and float(s) < end and str(w).strip()]
    row_ends = [0.0, 0.0, 0.0]
    for s, e, w in shown:
        x0, x1 = x_of(max(s, start)), x_of(min(e, end))
        row = next((r for r, last in enumerate(row_ends) if x0 >= last), 0)
        y = wtop + 6 + row * 36
        d.rectangle((x0, y, max(x0 + 2, x1), y + 30), fill=(52, 58, 74))
        d.text((x0 + 2, y + 5), w, font=font, fill=(255, 255, 255))
        row_ends[row] = max(x1, x0 + d.textlength(w, font=font)) + 4
    if words is None:
        d.text((pad + 8, wtop + 8), "（這段沒有逐字稿）", font=font, fill=(160, 160, 170))

    # ruler
    rtop = wtop + word_h + pad // 2
    step = next(s for s in (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300) if span / s <= 20)
    t = (int(start / step) + 1) * step if start % step else start
    while t <= end + 1e-6:
        x = x_of(t)
        d.line((x, top, x, rtop + 8), fill=(70, 74, 88))
        d.text((x + 3, rtop + 10), _clock(t), font=small, fill=(200, 200, 210))
        t += step

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, "PNG")
    return {"path": str(out_path), "start": round(start, 2), "end": round(end, 2),
            "words_shown": len(shown), "has_audio": env is not None}


def _clock(t: float) -> str:
    t = max(0.0, float(t))
    return f"{int(t // 60)}:{t % 60:04.1f}"
