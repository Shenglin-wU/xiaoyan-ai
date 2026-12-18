"""Every finished film is set to the loudness the platforms play at.

From the auto-edit-workspace review (2026-11-10, owner chose it): YouTube, Instagram and
Facebook turn every video to about -14 LUFS. A film mixed quieter plays quiet beside the
others, one mixed louder is turned down and its peaks were already squashed. 小言 left the
mix as it came out of the edit - a phone talk at -27 LUFS and a party at -9.

Integrated loudness is measured the way ITU-R BS.1770-4 / EBU R128 define it: the K-weighting
filter (a high shelf and a high pass), mean square in 400 ms blocks overlapping by 75 %, an
absolute gate at -70 LUFS and a relative gate 10 LU under the ungated loudness. scipy is not
shipped, so the filter is applied in the frequency domain, 30 s at a time (its impulse
response is a few milliseconds; the seams cost nothing measurable). The gain is then set to
the target; peaks the gain pushes past -1 dBFS are rounded off by a soft knee, so a loud
laugh is not clipped flat.
"""

from __future__ import annotations

import math
from typing import Any

TARGET_LUFS = -14.0
CEILING = 10 ** (-1.0 / 20)            # -1 dBFS
MAX_BOOST_DB = 15.0                     # a near-silent film is not blown up into hiss
MIN_CHANGE_DB = 0.5                     # already there: left alone
_CHUNK_S = 30


def _k_weighting_response(n_fft: int, rate: int):
    """|H|² of the BS.1770 K-weighting (pre-filter shelf × RLB high pass) at rfft bins,
    with the standard's own coefficients bilinear-designed for `rate`."""
    import numpy as np

    def biquad(b, a, w):
        z = np.exp(-1j * w)
        return (b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)

    # Shelf (stage 1) and high pass (stage 2) as in pyloudnorm / libebur128, for any rate.
    f0, g, q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    k = math.tan(math.pi * f0 / rate)
    vh, vb = 10 ** (g / 20), (10 ** (g / 20)) ** 0.4996667741545416
    a0 = 1 + k / q + k * k
    b1 = [(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0]
    a1 = [1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]
    f0, q = 38.13547087602444, 0.5003270373238773
    k = math.tan(math.pi * f0 / rate)
    a2 = [1.0, 2 * (k * k - 1) / (1 + k / q + k * k), (1 - k / q + k * k) / (1 + k / q + k * k)]
    b2 = [1.0, -2.0, 1.0]
    w = 2 * math.pi * np.fft.rfftfreq(n_fft, 1.0 / rate) / rate
    h = biquad(b1, a1, w) * biquad(b2, a2, w)
    return (np.abs(h) ** 2).astype("float32")


def block_powers(sound, n_samples: int, rate: int):
    """Mean square of the K-weighted sound (channels summed, as the standard weights a
    stereo pair) in 400 ms blocks every 100 ms."""
    import numpy as np

    step, block = int(0.1 * rate), int(0.4 * rate)
    chunk = _CHUNK_S * rate
    squares = []                             # K-weighted power per 100 ms step, both channels
    for a in range(0, n_samples, chunk):
        part = np.asarray(sound[:, a:min(n_samples, a + chunk)], dtype="float64")
        if not part.shape[1]:
            continue
        n_fft = part.shape[1]
        hsq = _k_weighting_response(n_fft, rate)
        weighted = np.fft.irfft(np.fft.rfft(part, axis=1) * np.sqrt(hsq), n=n_fft, axis=1)
        energy = (weighted ** 2).sum(axis=0)
        usable = (len(energy) // step) * step
        if usable:
            squares.append(energy[:usable].reshape(-1, step).mean(axis=1))
    if not squares:
        return np.zeros(0)
    steps = np.concatenate(squares)
    per_block = block // step
    if len(steps) < per_block:
        return np.array([steps.mean()]) if len(steps) else np.zeros(0)
    window = np.ones(per_block) / per_block
    return np.convolve(steps, window, mode="valid")


def integrated_lufs(sound, n_samples: int, rate: int) -> float | None:
    """BS.1770 integrated loudness, or None when everything is below the -70 LUFS gate."""
    import numpy as np

    powers = block_powers(sound, n_samples, rate)
    if not len(powers):
        return None
    loud = -0.691 + 10 * np.log10(np.maximum(powers, 1e-20))
    kept = powers[loud > -70.0]
    if not len(kept):
        return None
    relative = -0.691 + 10 * math.log10(float(kept.mean())) - 10.0
    gated = kept[(-0.691 + 10 * np.log10(kept)) > relative]
    if not len(gated):
        return None
    return -0.691 + 10 * math.log10(float(gated.mean()))


def _soft_knee(x, knee: float, ceiling: float):
    """Values past `knee` bend smoothly toward `ceiling` instead of being cut flat."""
    import numpy as np

    over = np.abs(x) > knee
    if over.any():
        span = ceiling - knee
        mag = np.abs(x[over])
        x[over] = np.sign(x[over]) * (knee + span * np.tanh((mag - knee) / span))
    return x


def normalise(sound, n_samples: int, rate: int, *, target: float = TARGET_LUFS) -> dict[str, Any]:
    """Set the whole mix to `target` LUFS in place. {"before", "after", "gain_db", "changed"}."""
    import numpy as np

    before = integrated_lufs(sound, n_samples, rate)
    if before is None:
        return {"before": None, "after": None, "gain_db": 0.0, "changed": False}
    gain_db = min(MAX_BOOST_DB, target - before)
    if abs(gain_db) < MIN_CHANGE_DB:
        return {"before": round(before, 1), "after": round(before, 1), "gain_db": 0.0, "changed": False}
    gain = 10 ** (gain_db / 20)
    knee = CEILING * 0.85
    chunk = _CHUNK_S * rate
    for a in range(0, n_samples, chunk):
        part = np.asarray(sound[:, a:min(n_samples, a + chunk)], dtype="float32") * gain
        sound[:, a:a + part.shape[1]] = _soft_knee(part, knee, CEILING)
    after = integrated_lufs(sound, n_samples, rate)
    return {"before": round(before, 1), "after": None if after is None else round(after, 1),
            "gain_db": round(gain_db, 1), "changed": True}
