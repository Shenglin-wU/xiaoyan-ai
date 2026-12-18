"""The steady noise under a voice, turned down.

Owner, 2026-11-15: 「防手震、降噪幫我做」, 「只學功能，自己重寫」 - the feature of an
open-source editor, written here from the textbook method (spectral gating) in numpy, with
none of that editor's code.

1. **What the noise is.** The recording is cut into tenths of a second and the quietest
   of them - the pauses between words - are taken as the room by itself: a fan, an air
   conditioner, traffic, the hiss of a phone microphone. Their spectrum is the noise
   profile, one level per frequency.
2. **Turned down where it is alone.** In every moment, each frequency that holds little
   more than that level is turned down; where the voice is well above it, nothing is
   touched. The gain opens at once (the start of a word is never clipped) and closes
   over a few hundredths of a second (the end of a word is not chopped), and it never
   goes below a floor: a little room is left, because dead silence between words sounds
   wrong and warbles.

It is refused, and said, in two cases: the recording has no quiet parts to learn the noise
from (music or a crowd from start to end - there is no telling them from the voice this
way), or it is already clean. What it did is measured on the result: the level of the quiet
parts before and after, and how much the loud parts (the voice) changed.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Optional

N_FFT = 1024
HOP = 256
SEGMENT_FRAMES = 19             # about a tenth of a second at 48 kHz
QUIET_SHARE = 0.10              # the quietest tenth of the recording is the room alone
MIN_RANGE_DB = 12.0             # quiet parts this far under the loud ones, or nothing to learn from
# What is heard in the quiet parts has to be a STEADY sound to be a noise: how much each
# frequency's level varies from one quiet tenth of a second to the next (std / mean, the
# median over frequencies). Measured 2026-11-15: white noise 0.17, the room behind a real
# talking clip 0.25; the "quiet parts" of party footage (music, a crowd) 0.41-0.83.
STEADY_NOISE_CV = 0.32
MIN_SEGMENTS = 30               # three seconds: less is too little to tell a room from a pause
CLEAN_BELOW_DB = -62.0          # a floor already this low is left alone
PROFILE_MAX_S = 600.0           # the first ten minutes are enough to hear the room
BLOCK_S = 20.0
RELEASE = 0.85                  # per frame (5 ms): the gate closes over ~35 ms

STRENGTHS = {
    # over-subtraction, floor (the most any frequency is turned down)
    "normal": (1.7, 10 ** (-14 / 20)),
    "strong": (2.3, 10 ** (-22 / 20)),
}


def _window():
    import numpy as np

    return np.sqrt(np.hanning(N_FFT + 1)[:-1]).astype(np.float32)


def _db(x: float) -> float:
    return 20.0 * math.log10(max(float(x), 1e-9))


@dataclass
class Profile:
    noise: object                   # magnitude per frequency bin (N_FFT // 2 + 1)
    floor_db: float                 # level of the quiet parts
    loud_db: float                  # level of the loud parts
    seconds: float                  # how much was listened to
    reason: str = ""                # why it cannot be used ("" = usable)
    varies: float = 0.0             # how much the quiet parts change (see STEADY_NOISE_CV)

    @property
    def usable(self) -> bool:
        return not self.reason


def _frames(mono):
    """The signal as overlapping windowed frames -> their spectra (frames x bins)."""
    import numpy as np

    n = (len(mono) - N_FFT) // HOP + 1
    if n <= 0:
        return None
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n)[:, None]
    return np.fft.rfft(mono[idx] * _window(), axis=1)


def profile_from(chunks: Iterable, rate: int = 48000) -> Optional[Profile]:
    """Listen to a recording (chunks of (channels, n) float32) and learn its noise."""
    import numpy as np

    seg_mag, seg_level = [], []
    carry = np.zeros(0, dtype=np.float32)
    heard = 0
    limit = int(PROFILE_MAX_S * rate)
    step = SEGMENT_FRAMES * HOP
    for pcm in chunks:
        if pcm is None or not pcm.shape[-1]:
            continue
        mono = np.asarray(pcm, dtype=np.float32)
        mono = mono.mean(axis=0) if mono.ndim == 2 else mono
        carry = np.concatenate([carry, mono])
        heard += len(mono)
        while len(carry) >= step + N_FFT:
            piece, carry = carry[:step + N_FFT - HOP], carry[step:]
            spec = _frames(piece)
            if spec is None:
                continue
            mag = np.abs(spec)
            seg_mag.append(mag.mean(axis=0).astype(np.float32))
            seg_level.append(float(np.sqrt(np.mean(piece[:step] ** 2))))
        if heard >= limit:
            break
    if len(seg_level) < MIN_SEGMENTS:
        return None
    level = np.asarray(seg_level)
    order = np.argsort(level)
    quiet = order[:max(6, int(len(order) * QUIET_SHARE))]
    loud = order[int(len(order) * 0.9):]
    floor_db, loud_db = _db(np.mean(level[quiet])), _db(np.mean(level[loud]))
    rooms = np.stack([seg_mag[i] for i in quiet])
    noise = np.median(rooms, axis=0)
    varies = float(np.median(rooms.std(axis=0) / np.maximum(rooms.mean(axis=0), 1e-9)))
    out = Profile(noise, floor_db, loud_db, heard / float(rate), varies=varies)
    if loud_db < -70.0:
        out.reason = "silent"
    elif floor_db <= CLEAN_BELOW_DB:
        out.reason = "clean"
    elif loud_db - floor_db < MIN_RANGE_DB or varies > STEADY_NOISE_CV:
        # No quiet parts at all, or what is in them keeps changing (quieter music, people
        # further off): not a noise this method can tell from the voice.
        out.reason = "no_quiet_parts"
    return out


def _gain(mag, noise, over: float, floor: float):
    """Per frame and frequency, how much is kept."""
    import numpy as np

    # A little smoothing in time first: one frame of noise is ragged, and gating a
    # ragged thing is what makes the warble.
    m = mag.copy()
    m[1:-1] = (mag[:-2] + 2 * mag[1:-1] + mag[2:]) / 4.0
    g = np.clip((m - over * noise[None, :]) / np.maximum(m, 1e-9), floor, 1.0)
    # ... and across neighbouring frequencies.
    g[:, 1:-1] = (g[:, :-2] + 2 * g[:, 1:-1] + g[:, 2:]) / 4.0
    prev = g[0]
    for i in range(len(g)):                       # opens at once, closes slowly
        prev = np.maximum(g[i], RELEASE * prev + (1.0 - RELEASE) * g[i])
        g[i] = prev
    return g


def _levels(x, rate: int) -> tuple[float, float]:
    """(quiet level, loud level) in dB of a (channels, n) signal, by tenths of a second."""
    import numpy as np

    mono = np.asarray(x, dtype=np.float32)
    mono = mono.mean(axis=0) if mono.ndim == 2 else mono
    step = max(1, int(0.1 * rate))
    n = len(mono) // step
    if n < 5:
        return -120.0, -120.0
    rms = np.sqrt(np.mean(mono[:n * step].reshape(n, step) ** 2, axis=1))
    rms = rms[rms > 1e-7] if (rms > 1e-7).sum() >= 5 else rms
    rms.sort()
    return _db(np.mean(rms[:max(1, len(rms) // 10)])), _db(np.mean(rms[int(len(rms) * 0.9):]))


def apply(sound, start: int, end: int, profile: Profile, rate: int = 48000, strong: bool = False,
          cancelled=None, level: float = 1.0) -> Optional[dict]:
    """Turn the noise down in sound[:, start:end] (float32, in place; a memmap is fine).
    Returns what was measured, or None when the stretch is too short to work on."""
    import numpy as np

    n = end - start
    if profile is None or not profile.usable or n < N_FFT * 4:
        return None
    over, floor = STRENGTHS["strong" if strong else "normal"]
    # `level`: the stretch is played at this volume, so its noise is that much louder
    # or quieter than the recording the profile was learnt from.
    noise = np.asarray(profile.noise, dtype=np.float32) * float(level or 1.0)
    win = _window()
    before = _levels(sound[:, start:end], rate)
    pad = 8 * N_FFT                                # context either side of a block: the gate's memory
    block = int(BLOCK_S * rate) // HOP * HOP
    channels = sound.shape[0]
    w2 = win * win
    pos = 0
    tail = None                                    # the UNTOUCHED end of the block before
    while pos < n:
        if cancelled is not None and cancelled():
            return None
        b = min(n, pos + block + pad)
        fresh = np.array(sound[:, start + pos:start + b], dtype=np.float32)
        x = fresh if tail is None else np.concatenate([tail, fresh], axis=1)
        lead = 0 if tail is None else tail.shape[1]
        length = x.shape[1]
        frames = (length - N_FFT) // HOP + 1 if length >= N_FFT else 0
        if frames <= 0:
            break
        idx = np.arange(N_FFT)[None, :] + HOP * np.arange(frames)[:, None]
        spec = np.fft.rfft(x[:, idx] * win, axis=2)                 # channels x frames x bins
        gain = _gain(np.abs(spec).mean(axis=0), noise, over, floor)
        y = np.fft.irfft(spec * gain[None, :, :], n=N_FFT, axis=2).astype(np.float32) * win
        quarters = N_FFT // HOP
        reach = (frames + quarters - 1) * HOP                        # samples the frames cover
        acc = np.zeros((channels, frames + quarters - 1, HOP), dtype=np.float32)
        wsum = np.zeros((frames + quarters - 1, HOP), dtype=np.float32)
        for k in range(quarters):                                    # overlap-add, a quarter at a time
            acc[:, k:k + frames, :] += y[:, :, k * HOP:(k + 1) * HOP]
            wsum[k:k + frames, :] += w2[k * HOP:(k + 1) * HOP]
        out = x.copy()                                               # what no frame reached stays as it was
        flat_w = wsum.reshape(-1)
        covered = flat_w > 0.1
        done = acc.reshape(channels, -1)
        out[:, :reach][:, covered] = done[:, covered] / flat_w[covered]
        last = b >= n
        keep_to = length if last else lead + block
        sound[:, start + pos:start + pos + (keep_to - lead)] = out[:, lead:keep_to]
        tail = x[:, max(0, keep_to - pad):keep_to].copy()
        pos += keep_to - lead
    after = _levels(sound[:, start:end], rate)
    return {"floor_before_db": round(before[0], 1), "floor_after_db": round(after[0], 1),
            "reduced_db": round(before[0] - after[0], 1),
            "voice_change_db": round(after[1] - before[1], 1), "strong": bool(strong)}


REASONS = {
    "no_quiet_parts": "這段聲音從頭到尾都有音樂或人聲在變化，找不到只有穩定底噪的安靜片段，所以沒有降噪——硬降會把想留的聲音一起吃掉",
    "too_short": "這段錄音太短（不到三秒），聽不出哪些是底噪",
    "clean": "原本的聲音就很乾淨，沒有需要降的底噪",
    "silent": "這段幾乎沒有聲音",
}
