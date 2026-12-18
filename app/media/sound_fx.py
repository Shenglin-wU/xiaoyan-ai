"""Sound effects made on this machine: whoosh, pop, ding, impact, riser, tick.

High-view short videos tie a sound to what moves - a whoosh under a transition, a pop
when a picture or a word lands, an impact under the opening title, a tick per list
item. whoosh / swish / riser are synthesised (numpy only - no scipy in the shipped
environment); pop / ding / tick / impact play one of a few CC0 recordings (Kenney,
app/media/sfx - chosen by the owner 2026-11-10), pitched a little per use. Either way each
use sounds slightly different (its seed is its time), at 48 kHz stereo.

Mixed into the film's own sound by video_editor (Plan.sfx), under the voice.
"""

from __future__ import annotations

RATE = 48_000
KINDS = ("whoosh", "pop", "ding", "impact", "riser", "tick", "swish")


def _noise(n: int, rng):
    import numpy as np

    return rng.standard_normal(n).astype(np.float32)


def _sweep_filter(x, lo_hz: float, hi_hz: float, rising: bool, width: float = 0.6):
    """Band-pass `x` with a centre that moves from lo to hi (or back), frame by frame
    in the frequency domain (overlap-add, Hann windows)."""
    import numpy as np

    n = len(x)
    frame = 1024
    hop = frame // 2
    win = np.hanning(frame).astype(np.float32)
    out = np.zeros(n + frame, dtype=np.float32)
    freqs = np.fft.rfftfreq(frame, 1 / RATE)
    frames = max(1, (n - frame) // hop + 1)
    for k in range(frames):
        a = k * hop
        seg = x[a:a + frame]
        if len(seg) < frame:
            seg = np.pad(seg, (0, frame - len(seg)))
        p = k / max(1, frames - 1)
        p = p if rising else 1 - p
        centre = lo_hz * (hi_hz / lo_hz) ** p
        band = np.exp(-0.5 * (np.log(np.maximum(freqs, 1.0) / centre) / width) ** 2).astype(np.float32)
        out[a:a + frame] += np.fft.irfft(np.fft.rfft(seg * win) * band, frame).astype(np.float32)
    return out[:n]


def _env(n: int, attack: float):
    """A swell: up over `attack` of the length, down over the rest (curved)."""
    import numpy as np

    t = np.linspace(0, 1, n, dtype=np.float32)
    a = max(1e-3, attack)
    up = np.clip(t / a, 0, 1) ** 2
    down = np.clip((1 - t) / max(1e-3, 1 - a), 0, 1) ** 1.6
    return np.minimum(up, down)


def _normal(x, peak: float = 0.9):
    import numpy as np

    m = float(np.abs(x).max()) if len(x) else 0.0
    return (x * (peak / m)).astype(np.float32) if m > 0 else x


# Recorded effects (Kenney, CC0 - app/media/sfx/README.md) for the kinds a recording does
# better than a formula: a real drop, chime, tick and punch. The owner chose them on
# 2026-11-10 (auto-edit-workspace review). whoosh / swish / riser stay synthesised.
_DECODED: dict = {}


def _recordings(kind: str) -> list:
    from pathlib import Path

    folder = Path(__file__).resolve().parent / "sfx"
    return sorted(folder.glob(f"{kind}_*.ogg")) if folder.is_dir() else []


def _decode(path) -> "object | None":
    """(2, n) float32 at RATE, cached; None when it cannot be read."""
    key = str(path)
    if key in _DECODED:
        return _DECODED[key]
    try:
        import av
        import numpy as np

        container = av.open(key)
        try:
            resampler = av.AudioResampler(format="fltp", layout="stereo", rate=RATE)
            parts = []
            for frame in container.decode(audio=0):
                for out in resampler.resample(frame):
                    parts.append(out.to_ndarray())
            for out in resampler.resample(None):
                parts.append(out.to_ndarray())
        finally:
            container.close()
        pcm = np.concatenate(parts, axis=1).astype(np.float32) if parts else None
    except Exception:  # noqa: BLE001 - a recording that cannot be read: the formula plays
        pcm = None
    _DECODED[key] = pcm
    return pcm


def _recorded(kind: str, rng):
    """One of the kind's recordings, chosen and pitched by the seed (±5 %), or None."""
    import numpy as np

    files = _recordings(kind)
    if not files:
        return None
    pcm = _decode(files[int(rng.integers(len(files)))])
    if pcm is None or not pcm.shape[1]:
        return None
    ratio = 1.0 + (rng.random() - 0.5) * 0.1            # a little higher or lower each time
    n = max(1, int(pcm.shape[1] / ratio))
    src = np.linspace(0, pcm.shape[1] - 1, n)
    shifted = np.stack([np.interp(src, np.arange(pcm.shape[1]), ch) for ch in pcm]).astype(np.float32)
    return np.stack([_normal(ch, 0.8) for ch in shifted]) if float(np.abs(shifted).max()) > 0 else None


def make(kind: str, seed: int = 0, seconds: float = None):
    """(2, n) float32 stereo of one effect."""
    import numpy as np

    rng = np.random.default_rng(seed)
    if kind in ("pop", "ding", "tick", "impact") and seconds is None:
        recorded = _recorded(kind, rng)
        if recorded is not None:
            return recorded
    if kind in ("whoosh", "swish"):
        dur = seconds or (0.45 if kind == "whoosh" else 0.25)
        n = int(dur * RATE)
        x = _sweep_filter(_noise(n, rng), 300, 4500 if kind == "whoosh" else 7000, rising=True,
                          width=0.55 + 0.15 * rng.random())
        x = _normal(x * _env(n, 0.55 + 0.1 * rng.random()), 0.7)
        pan = np.linspace(-0.6, 0.6, n, dtype=np.float32) * (1 if rng.random() > 0.5 else -1)
        return np.stack([x * (1 - pan) / 1.6, x * (1 + pan) / 1.6]).astype(np.float32)
    if kind == "riser":
        dur = seconds or 0.9
        n = int(dur * RATE)
        x = _sweep_filter(_noise(n, rng), 200, 6000, rising=True, width=0.45)
        x = _normal(x * np.linspace(0, 1, n, dtype=np.float32) ** 2, 0.6)
        return np.stack([x, x])
    if kind == "pop":
        n = int(0.09 * RATE)
        t = np.arange(n, dtype=np.float32) / RATE
        f0 = 700 + 200 * rng.random()
        freq = f0 * np.exp(-t * 18)                      # a quick downward blip
        phase = 2 * np.pi * np.cumsum(freq) / RATE
        x = np.sin(phase) * np.exp(-t * 45)
        click = np.zeros(n, dtype=np.float32)
        click[:60] = rng.standard_normal(60) * np.linspace(0.6, 0, 60)
        x = _normal((x + click).astype(np.float32), 0.75)
        return np.stack([x, x])
    if kind == "ding":
        n = int(0.8 * RATE)
        t = np.arange(n, dtype=np.float32) / RATE
        base = 1300 + 200 * rng.random()
        x = sum(a * np.sin(2 * np.pi * base * r * t) * np.exp(-t * d)
                for r, a, d in ((1.0, 1.0, 4.5), (2.76, 0.45, 7.0), (5.4, 0.25, 11.0)))
        x = _normal(x.astype(np.float32) * np.minimum(1.0, t / 0.004), 0.6)
        return np.stack([x, x])
    if kind == "impact":
        n = int(0.8 * RATE)
        t = np.arange(n, dtype=np.float32) / RATE
        freq = 90 * np.exp(-t * 5) + 38
        body = np.sin(2 * np.pi * np.cumsum(freq) / RATE) * np.exp(-t * 4.5)
        crack = _sweep_filter(_noise(n, rng), 2500, 600, rising=True) * np.exp(-t * 30)
        x = _normal((body + 0.5 * crack).astype(np.float32), 0.85)
        return np.stack([x, x])
    if kind == "tick":
        n = int(0.03 * RATE)
        x = _normal((rng.standard_normal(n) * np.exp(-np.arange(n) / (n / 6))).astype(np.float32), 0.5)
        return np.stack([x, x])
    raise ValueError(kind)


def mix_into(sound, n_samples: int, events, gain: float = 0.55) -> int:
    """Add each (seconds, kind) effect into the film's (2, n) sound, in place; returns
    how many landed. Each use of a kind sounds a little different (seeded by time)."""
    placed = 0
    for at, kind in events:
        if kind not in KINDS:
            continue
        fx = make(kind, seed=int(at * 1000) & 0xFFFF)
        i = int(max(0.0, at) * RATE)
        if kind in ("whoosh", "swish", "riser"):
            i = max(0, i - int(fx.shape[1] * 0.55))      # the swell peaks on the moment
        j = min(n_samples, i + fx.shape[1])
        if j <= i:
            continue
        sound[:, i:j] += fx[:, :j - i] * gain
        placed += 1
    return placed


def spaced(events, gap: float = 0.25):
    """Effects closer than `gap` seconds collapse into the first (no machine-gun pops)."""
    out = []
    for at, kind in sorted(events):
        if out and at - out[-1][0] < gap:
            continue
        out.append((at, kind))
    return out


# Measured on 100 high-view Shorts (2026-10-09, docs/short_video_reference.md): half use
# sound effects at all and the median is two - a sound on every cut and every caption
# (14-17 in a 35 s film) is what made ours sound busy.
SECONDS_PER_EFFECT = 10.0
_RANK = {"impact": 0, "riser": 1, "whoosh": 2, "ding": 3, "swish": 4, "pop": 5, "tick": 6}


def budget(events, total: float, per: float = SECONDS_PER_EFFECT):
    """At most one effect per `per` seconds of film (two at least), the strongest kinds
    kept first, in time order."""
    keep = max(2, round(total / per))
    if len(events) <= keep:
        return list(events)
    chosen = sorted(events, key=lambda e: (_RANK.get(e[1], 9), e[0]))[:keep]
    return sorted(chosen)


def seconds_of(kind: str) -> float:
    return {"whoosh": 0.45, "swish": 0.25, "riser": 0.9, "pop": 0.09, "ding": 0.8,
            "impact": 0.8, "tick": 0.03}.get(kind, 0.3)

