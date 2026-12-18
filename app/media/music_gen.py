"""Background music made on this computer: no service, no cost, no licence question.

「做成一支有配樂感的短片」 came back silent: the only music generator (Lyria) is a
paid service the owner chose not to use. A background track for a short video does
not need a model. Six moods, each a tempo, a key, a chord progression and an
arrangement (pad or electric piano, bass, an arpeggio, a light melody, drums), all
synthesised with numpy at 48 kHz and fitted to the exact length asked for.

Chosen to stay consonant: chord tones and a pentatonic melody only, soft envelopes,
a gentle bus compressor and a ceiling well under clipping. It is background music,
mixed to sit under speech.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

SR = 48_000

# Semitones from the key's root for scale degrees (major / natural minor).
_MAJOR = (0, 2, 4, 5, 7, 9, 11)
_MINOR = (0, 2, 3, 5, 7, 8, 10)


@dataclass(frozen=True)
class Mood:
    name: str
    label: str
    bpm: int
    root: int                  # MIDI note of the key's root (around C3-A3)
    minor: bool
    progression: tuple         # scale degrees (0-based) of the chords, one per bar
    keys: str                  # "pad" or "epiano" or "pluck"
    drums: str                 # "none" / "soft" / "pop" / "four"
    swing: float = 0.0


MOODS = {
    "cheerful": Mood("cheerful", "歡樂輕快", 118, 55, False, (0, 4, 5, 3), "pluck", "pop"),
    "warm": Mood("warm", "溫馨", 86, 53, False, (0, 5, 3, 4), "epiano", "soft"),
    "lofi": Mood("lofi", "輕鬆 lofi", 76, 57, True, (0, 5, 2, 6), "epiano", "soft", swing=0.12),
    "energetic": Mood("energetic", "動感", 126, 52, False, (5, 3, 0, 4), "pad", "four"),
    "emotional": Mood("emotional", "感性抒情", 70, 50, True, (0, 5, 2, 6), "pad", "none"),
    "tech": Mood("tech", "科技感", 110, 50, True, (0, 0, 5, 6), "pluck", "four"),
}
_ALIASES = {"歡樂": "cheerful", "開心": "cheerful", "輕快": "cheerful", "溫馨": "warm", "溫暖": "warm",
            "lofi": "lofi", "輕鬆": "lofi", "放鬆": "lofi", "chill": "lofi", "動感": "energetic",
            "熱血": "energetic", "活力": "energetic", "感性": "emotional", "抒情": "emotional",
            "感動": "emotional", "科技": "tech", "未來": "tech", "商務": "tech"}


def mood_for(text: str) -> Mood:
    t = (text or "").strip().lower()
    if t in MOODS:
        return MOODS[t]
    for word, key in _ALIASES.items():
        if word in t:
            return MOODS[key]
    return MOODS["cheerful"]


def _hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def _chord(mood: Mood, degree: int) -> list[int]:
    scale = _MINOR if mood.minor else _MAJOR
    notes = []
    for step in (0, 2, 4, 6) if mood.keys == "epiano" else (0, 2, 4):
        idx = degree + step
        notes.append(mood.root + scale[idx % 7] + 12 * (idx // 7))
    return notes


def _env(n: int, attack: float, release: float, sustain: float = 1.0):
    import numpy as np

    a, r = max(1, int(attack * SR)), max(1, int(release * SR))
    e = np.full(n, sustain, np.float32)
    e[:min(a, n)] = np.linspace(0, sustain, min(a, n), dtype=np.float32)
    if r < n:
        e[-r:] *= np.linspace(1, 0, r, dtype=np.float32)
    return e


def _tone(freq: float, n: int, kind: str, rng):
    import numpy as np

    t = np.arange(n, dtype=np.float32) / SR
    if kind == "pad":                       # three detuned saws, softened by a one-pole filter
        sig = sum(((t * freq * d) % 1.0) * 2 - 1 for d in (0.997, 1.0, 1.004)) / 3
        return _lowpass(sig.astype(np.float32), 0.04) * _env(n, 0.35, 0.4, 0.9)
    if kind == "epiano":                    # sine + a few harmonics, struck and decaying
        sig = (np.sin(2 * np.pi * freq * t) + 0.35 * np.sin(4 * np.pi * freq * t)
               + 0.12 * np.sin(6 * np.pi * freq * t + 0.3))
        decay = np.exp(-t * (2.2 + freq / 900)).astype(np.float32)
        return (sig * decay * _env(n, 0.004, 0.08)).astype(np.float32)
    if kind == "pluck":                     # bright and short
        sig = np.sin(2 * np.pi * freq * t) + 0.5 * np.sin(4 * np.pi * freq * t) + 0.2 * np.sin(6 * np.pi * freq * t)
        return (sig * np.exp(-t * 7.0) * _env(n, 0.002, 0.03)).astype(np.float32)
    if kind == "bass":
        sig = np.sin(2 * np.pi * freq * t) + 0.25 * np.sin(4 * np.pi * freq * t)
        return (sig * _env(n, 0.01, 0.06, 0.95)).astype(np.float32)
    if kind == "lead":
        vib = 1 + 0.004 * np.sin(2 * np.pi * 5.0 * t)
        sig = np.sin(2 * np.pi * freq * t * vib) + 0.15 * np.sin(4 * np.pi * freq * t)
        return (sig * _env(n, 0.03, 0.12, 0.8)).astype(np.float32)
    return np.zeros(n, np.float32)


def _lowpass(x, k: float):
    """A soft low-pass (two moving averages): numpy only, no scipy on users' machines."""
    import numpy as np

    w = max(1, int(1 / k))
    kernel = np.ones(w, np.float32) / w
    return np.convolve(np.convolve(x, kernel, mode="same"), kernel, mode="same").astype(x.dtype)


def _drum(kind: str, rng):
    import numpy as np

    if kind == "kick":
        n = int(0.32 * SR)
        t = np.arange(n, dtype=np.float32) / SR
        f = 48 + 90 * np.exp(-t * 28)
        return (np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 9)).astype(np.float32)
    if kind == "snare":
        n = int(0.2 * SR)
        t = np.arange(n, dtype=np.float32) / SR
        noise = rng.standard_normal(n).astype(np.float32)
        body = np.sin(2 * np.pi * 190 * t)
        return ((0.6 * noise * np.exp(-t * 22)) + 0.4 * body * np.exp(-t * 30)).astype(np.float32)
    n = int(0.05 * SR)                       # closed hi-hat
    noise = rng.standard_normal(n).astype(np.float32)
    hp = np.diff(noise, prepend=0)
    return (hp * np.exp(-np.arange(n) / SR * 90)).astype(np.float32)


def _place(track, sound, at: int, gain: float) -> None:
    end = min(track.shape[0], at + sound.shape[0])
    if end > at:
        track[at:end] += sound[:end - at] * gain


def _intensity(bar_index: int, peak_bar: Optional[int]) -> float:
    """How full the arrangement is in this bar: quiet before the high point, building
    over the two bars before it, everything in for four bars from it, then a little
    back. Without a high point every bar is full (the old track)."""
    if peak_bar is None:
        return 1.0
    if bar_index < peak_bar - 2:
        return 0.55
    if bar_index < peak_bar:
        return 0.78
    if bar_index < peak_bar + 4:
        return 1.0
    return 0.82


def generate(mood: str = "cheerful", seconds: float = 30.0, *, bpm: Optional[int] = None,
             seed: int = 7, peak_at: Optional[float] = None):
    """A stereo float32 array (2, n) of background music, exactly `seconds` long.

    `peak_at` (seconds) puts the track's high point there - the bar where everything
    comes in, with a crash on its downbeat - so a film's liveliest shot gets the music's
    climax (owner, 2026-10-10: 音樂高潮對準最熱鬧的畫面)."""
    import numpy as np

    m = mood_for(mood)
    tempo = int(bpm or m.bpm)
    seconds = max(4.0, min(600.0, float(seconds)))
    n = int(seconds * SR)
    rng = np.random.default_rng(seed)
    beat = 60.0 / tempo
    bar = 4 * beat
    keys = np.zeros(n, np.float32)
    bass = np.zeros(n, np.float32)
    arp = np.zeros(n, np.float32)
    lead = np.zeros(n, np.float32)
    drums = np.zeros(n, np.float32)
    scale = _MINOR if m.minor else _MAJOR
    penta = [scale[i] for i in ((0, 2, 4, 5, 6) if m.minor else (0, 1, 2, 4, 5))]
    bars = int(np.ceil(seconds / bar)) + 1
    peak_bar = int(max(0.0, float(peak_at)) // bar) if peak_at is not None else None
    melody_on = m.name not in ("tech",)
    last_note = m.root + 24
    for b in range(bars):
        start = b * bar
        at = int(start * SR)
        if at >= n:
            break
        chord = _chord(m, m.progression[b % len(m.progression)])
        span = int(bar * SR)
        full = _intensity(b, peak_bar)
        if peak_bar is not None and b == peak_bar:
            # A crash on the high point's downbeat: noise that rings out over a bar.
            ring = int(min(bar, 1.6) * SR)
            crash = rng.standard_normal(ring).astype(np.float32)
            crash = _lowpass(crash, 0.6) * np.exp(-np.linspace(0, 5, ring)).astype(np.float32)
            _place(drums, crash, at, 0.22)
        # Keys: the chord held (pad) or struck twice a bar (epiano / pluck stabs).
        if m.keys == "pad":
            for note in chord:
                _place(keys, _tone(_hz(note + 12), span, "pad", rng), at, 0.16 * (0.7 + 0.3 * full))
        else:
            hits = (0, 2) if m.keys == "epiano" else (0, 1.5, 2.5)
            for h in hits:
                for note in chord:
                    _place(keys, _tone(_hz(note + 12), int(beat * 1.8 * SR), m.keys, rng),
                           at + int(h * beat * SR), 0.11 * (0.7 + 0.3 * full))
        # Bass: the root on each beat (octave below), lighter off-beats.
        for q in range(4):
            note = chord[0] - 12
            _place(bass, _tone(_hz(note), int(beat * 0.9 * SR), "bass", rng), at + int(q * beat * SR),
                   (0.30 if q % 2 == 0 else 0.22) * full)
        # Arpeggio in eighths through the chord, an octave up.
        if m.name in ("cheerful", "tech", "energetic") and full >= 0.75:
            for e in range(8):
                note = chord[e % len(chord)] + 24
                sw = m.swing * beat if e % 2 else 0
                _place(arp, _tone(_hz(note), int(beat * 0.45 * SR), "pluck", rng),
                       at + int((e * beat / 2 + sw) * SR), 0.05)
        # A light melody from the pentatonic scale, moving by small steps.
        if melody_on and b >= 1 and full >= 0.75:   # the first bar sets the groove alone
            for q in range(4):
                if rng.random() < 0.35:
                    continue
                candidates = [m.root + 24 + p + 12 * o for p in penta for o in (0, 1)]
                candidates.sort(key=lambda c: abs(c - last_note) + rng.random() * 4)
                last_note = candidates[0]
                length = beat * (2 if rng.random() < 0.3 else 1)
                _place(lead, _tone(_hz(last_note), int(length * 0.95 * SR), "lead", rng),
                       at + int(q * beat * SR), 0.07)
        # Drums.
        if m.drums != "none":
            for q in range(4):
                t0 = at + int(q * beat * SR)
                if m.drums == "four" or q in (0, 2):
                    _place(drums, _drum("kick", rng), t0, (0.55 if m.drums != "soft" else 0.38) * full)
                if q in (1, 3) and full >= 0.75:
                    _place(drums, _drum("snare", rng), t0, 0.22 if m.drums != "soft" else 0.12)
                for e in (0, 1):
                    sw = m.swing * beat if e else 0
                    _place(drums, _drum("hat", rng), t0 + int((e * beat / 2 + sw) * SR),
                           (0.05 if m.drums == "soft" else 0.08) * full)
    # Pumping: the keys and arpeggio duck on every beat and swell back (the side-chain
    # sound of modern pop), a room on keys / melody (two short echoes), claps doubling
    # the backbeat where the arrangement is full.
    t_axis = np.arange(n, dtype=np.float32) / SR
    phase = (t_axis % beat) / beat
    pump = (0.55 + 0.45 * np.minimum(1.0, phase / 0.45)).astype(np.float32)
    keys = keys * pump
    arp = arp * pump

    def room(x):
        out = x.copy()
        for delay, g in ((0.083, 0.28), (0.157, 0.18)):
            d = int(delay * SR)
            out[d:] += x[:-d] * g
        return out

    keys, lead = room(keys), room(lead)
    if m.drums != "none":
        clap = np.zeros(n, np.float32)
        for b in range(bars):
            if _intensity(b, peak_bar) < 0.95:
                continue
            for q in (1, 3):
                at = int((b * bar + q * beat) * SR)
                if at >= n:
                    break
                burst = rng.standard_normal(int(0.12 * SR)).astype(np.float32)
                burst *= np.exp(-np.linspace(0, 9, burst.size)).astype(np.float32)
                _place(clap, _lowpass(burst, 0.5) - _lowpass(burst, 0.05), at, 0.16)
        drums = drums + clap
    # Stereo: keys and arpeggio slightly apart, bass / drums / melody centred.
    left = keys * 0.9 + arp * 0.6 + bass + drums + lead
    right = keys * 0.75 + arp * 1.0 + bass + drums + lead
    mix = np.stack([left, right]).astype(np.float32)
    # Gentle bus compression (soft knee) and a ceiling at -3 dBFS.
    peak = float(np.abs(mix).max()) or 1.0
    mix = np.tanh(mix / peak * 1.4) / np.tanh(1.4)
    mix *= 0.7
    fade = min(n // 4, int(1.5 * SR))
    mix[:, :int(0.4 * SR)] *= np.linspace(0, 1, int(0.4 * SR), dtype=np.float32)
    mix[:, n - fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    return mix, {"mood": m.name, "label": m.label, "bpm": tempo, "seconds": round(n / SR, 2)}


def write_wav(mix, path) -> None:
    import wave

    import numpy as np

    pcm = (np.clip(mix.T, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
