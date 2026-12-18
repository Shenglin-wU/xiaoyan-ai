"""Look at footage and music the way an editor does before cutting.

highlights(): which seconds of a long clip are worth keeping - where something moves,
where someone talks or the crowd is loud, where the picture is sharp and properly
exposed - picked as a few separate moments, in the order they happened.

beats(): where the beat falls in a piece of music, so cuts can land on it.

Both are measured, not guessed: footage is sampled a few times a second at a tiny
size, music is read as an onset envelope. Nothing leaves the machine.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

SAMPLE_FPS = 4.0


def _zscore(values):
    import numpy as np

    v = np.asarray(values, dtype=np.float32)
    if v.size == 0:
        return v
    sd = float(v.std())
    return (v - float(v.mean())) / (sd if sd > 1e-6 else 1.0)


def _loudness_per_second(path: Path, seconds: int):
    """RMS of the sound for each whole second; zeros when there is no sound."""
    import av
    import numpy as np

    out = np.zeros(max(1, seconds), dtype=np.float32)
    try:
        with av.open(str(path)) as box:
            stream = next((s for s in box.streams if s.type == "audio"), None)
            if stream is None:
                return out
            resampler = av.AudioResampler(format="flt", layout="mono", rate=8000)
            sums = np.zeros_like(out)
            counts = np.zeros_like(out)
            pos = 0
            for frame in box.decode(stream):
                for res in resampler.resample(frame):
                    pcm = res.to_ndarray().reshape(-1)
                    idx = (pos + np.arange(pcm.shape[0])) // 8000
                    keep = idx < out.shape[0]
                    np.add.at(sums, idx[keep], pcm[keep] ** 2)
                    np.add.at(counts, idx[keep], 1)
                    pos += pcm.shape[0]
            return np.sqrt(sums / np.maximum(counts, 1))
    except Exception:  # noqa: BLE001 - footage with unreadable sound is judged on picture
        return out


def frame_scores(path: Path) -> dict:
    """Per-second motion, sharpness, exposure and loudness of a clip."""
    import av
    import numpy as np

    motion, sharp, light = [], [], []
    with av.open(str(path)) as box:
        video = next(s for s in box.streams if s.type == "video")
        video.thread_type = "AUTO"
        duration = float(box.duration) / 1_000_000 if box.duration else 0.0
        step = 1.0 / SAMPLE_FPS
        next_t = 0.0
        prev = None
        per_second: dict[int, list] = {}
        for frame in box.decode(video):
            if frame.pts is None:
                continue
            t = float(frame.pts * video.time_base)
            if t + 1e-6 < next_t:
                continue
            next_t = t + step
            g = frame.reformat(width=96, height=54, format="gray").to_ndarray().astype(np.float32)
            lap = (np.abs(4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:])
                   .mean())
            m = float(np.abs(g - prev).mean()) if prev is not None else 0.0
            prev = g
            per_second.setdefault(int(t), []).append((m, float(lap), float(g.mean())))
    seconds = max(int(math.ceil(duration)), (max(per_second) + 1) if per_second else 1)
    for s in range(seconds):
        rows = per_second.get(s) or [(0.0, 0.0, 0.0)]
        motion.append(sum(r[0] for r in rows) / len(rows))
        sharp.append(sum(r[1] for r in rows) / len(rows))
        light.append(sum(r[2] for r in rows) / len(rows))
    loud = _loudness_per_second(path, seconds)
    return {"seconds": seconds, "duration": duration or float(seconds), "motion": motion,
            "sharpness": sharp, "brightness": light, "loudness": [float(x) for x in loud]}


def highlights(path: Path, target_seconds: float, *, segment_seconds: Optional[float] = None,
               within: Optional[tuple] = None, seen: tuple = ()) -> list[tuple[float, float, float]]:
    """The best separate moments, totalling about `target_seconds`, in time order.

    Returns [(start, end, score)] in seconds of the FILE. `within` = (start, end) keeps
    the picks inside that part of the file (a clip that is only part of it); `seen` =
    [(second, energy 0-10)] are moments the vision model saw (a laugh, a reveal) - motion
    and loudness alone picked people walking past the camera over a quiet punchline.
    """
    import numpy as np

    sc = frame_scores(path)
    n = sc["seconds"]
    duration = sc["duration"]
    lo = max(0.0, float(within[0] or 0.0)) if within else 0.0
    hi = min(duration, float(within[1])) if within and within[1] is not None else duration
    if hi - lo <= target_seconds + 0.5:
        return [(round(lo, 2), round(hi, 2), 1.0)]
    score = (0.45 * _zscore(sc["motion"]) + 0.35 * _zscore(sc["loudness"])
             + 0.20 * _zscore(sc["sharpness"]))
    light = np.asarray(sc["brightness"], dtype=np.float32)
    score = score - 2.0 * ((light < 25) | (light > 235))            # black or blown-out
    for t, energy in seen:
        # A seen moment and the second before / two after it (the build-up and the
        # reaction belong to it).
        k = int(float(t))
        score[max(0, k - 1):min(n, k + 3)] += 1.6 * max(0.0, min(10.0, float(energy))) / 10.0
    outside = np.ones(n, dtype=bool)
    outside[int(math.ceil(lo)):max(int(math.ceil(lo)), int(hi))] = False
    score = np.where(outside, -1e3, score)
    seg = float(segment_seconds or max(2.0, min(6.0, target_seconds / 5)))
    win = max(1, int(round(seg)))
    if n <= win:
        return [(0.0, round(duration, 2), float(score.mean()))]
    window = np.convolve(score, np.ones(win) / win, mode="valid")    # start second -> mean
    taken = np.zeros(n, dtype=bool)
    chosen: list[tuple[int, int]] = []
    total = 0.0
    for start in np.argsort(-window):
        if total >= target_seconds - 0.25:
            break
        s, e = int(start), min(n, int(start) + win)
        if window[start] < -100:                                    # reaches outside `within`
            continue
        # Windows may touch: a busy stretch longer than one window becomes one longer
        # moment. (Leaving a gap between picks pushed the second half of a 4-second
        # stretch out and took the calm second before it instead.)
        if taken[s:e].any():
            continue
        length = min(e - s, target_seconds - total, hi - s)
        if length < 1.0:
            continue
        taken[s:s + int(math.ceil(length))] = True
        chosen.append((s, s + length))
        total += length
    # A window that overlaps a pick is skipped, so the picks can run out short of the
    # length asked (「剪 2 分鐘」 came out 1 min 29 s, 2026-10-27). The rest is filled a
    # second at a time, next to what was picked first (longer pieces, not new jumps),
    # the best-scoring second first.
    first_i, last_i = int(math.ceil(lo)), min(n, int(hi))
    while total < target_seconds - 0.25:
        free = [k for k in range(first_i, last_i) if not taken[k]]
        if not free:
            break
        beside = [k for k in free if (k > 0 and taken[k - 1]) or (k + 1 < n and taken[k + 1])]
        k = max(beside or free, key=lambda i: float(score[i]))
        length = min(1.0, target_seconds - total, hi - k)
        if length < 0.25:
            break
        taken[k] = True
        chosen.append((k, k + length))
        total += length
    chosen.sort()
    merged: list[list[float]] = []
    for s, e in chosen:
        if merged and s <= merged[-1][1] + 1e-6:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([float(s), float(e)])
    return [(round(s, 2), round(min(e, duration), 2),
             float(score[int(s):max(int(s) + 1, int(e))].mean())) for s, e in merged]


def beats(path: Path) -> dict:
    """{"bpm", "period", "beats": [seconds...], "duration"} for a piece of music."""
    import av
    import numpy as np

    sr = 22050
    parts = []
    with av.open(str(path)) as box:
        stream = next((s for s in box.streams if s.type == "audio"), None)
        if stream is None:
            return {"bpm": 0.0, "period": 0.0, "beats": [], "duration": 0.0}
        resampler = av.AudioResampler(format="flt", layout="mono", rate=sr)
        for frame in box.decode(stream):
            for res in resampler.resample(frame):
                parts.append(res.to_ndarray().reshape(-1))
    if not parts:
        return {"bpm": 0.0, "period": 0.0, "beats": [], "duration": 0.0}
    pcm = np.concatenate(parts).astype(np.float32)
    duration = pcm.shape[0] / sr
    hop, win = 256, 512
    n = 1 + max(0, (pcm.shape[0] - win) // hop)
    if n < 8:
        return {"bpm": 0.0, "period": 0.0, "beats": [], "duration": duration}
    frames = np.lib.stride_tricks.as_strided(pcm, shape=(n, win),
                                             strides=(pcm.strides[0] * hop, pcm.strides[0]))
    spec = np.log1p(np.abs(np.fft.rfft(frames * np.hanning(win), axis=1)))
    flux = np.maximum(0.0, np.diff(spec, axis=0)).sum(axis=1)
    flux = np.concatenate([[0.0], flux])
    flux = np.maximum(flux - np.convolve(flux, np.ones(32) / 32, mode="same"), 0.0)
    fps = sr / hop
    times = (np.arange(n) * hop + win / 2) / sr          # each frame's centre
    # Tempo: where the envelope repeats best between 60 and 180 BPM, refined between
    # lags (a whole-frame lag read a 120 BPM track as 117.5 and drifted off the beat).
    ac = np.correlate(flux, flux, mode="full")[flux.shape[0] - 1:]
    lo, hi = int(fps * 60 / 180), int(fps * 60 / 60)
    if hi + 1 >= ac.shape[0] or lo >= hi:
        return {"bpm": 0.0, "period": 0.0, "beats": [], "duration": duration}
    lags = np.arange(lo, hi)
    weight = np.exp(-0.5 * (np.log2((60 * fps / lags) / 120.0) / 0.9) ** 2)   # favour ~120
    i = int(np.argmax(ac[lo:hi] * weight)) + lo
    y0, y1, y2 = ac[i - 1], ac[i], ac[i + 1]
    denom = y0 - 2 * y1 + y2
    lag = i + (0.5 * (y0 - y2) / denom if abs(denom) > 1e-9 else 0.0)
    period = lag / fps
    # Phase: the offset (5 ms steps) whose beat grid lands on the most onset energy.
    offsets = np.arange(0.0, period, 0.005)
    best, phase = -1.0, 0.0
    for off in offsets:
        grid = np.arange(off, duration, period)
        energy = float(np.interp(grid, times, flux).sum())
        if energy > best:
            best, phase = energy, float(off)
    grid = np.arange(phase, duration, period)
    return {"bpm": round(60.0 / period, 1), "period": round(period, 4),
            "beats": [round(float(t), 3) for t in grid], "duration": round(duration, 2)}
