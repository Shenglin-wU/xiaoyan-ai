"""Prosody mapping (任務-FB §十一) — turn a 0.85–1.35 speech-rate multiplier into a
Windows SAPI Rate value.

SAPI's SpeechSynthesizer.Rate is an integer from -10 (slowest) to +10 (fastest),
where 0 is the natural rate. We map the multiplier linearly so 1.0 → 0 and the
default 1.18 → about +2 (a touch quicker, natural). Pure + testable.
"""

from __future__ import annotations

from app.voice import voice_settings as vs

SAPI_MIN = -10
SAPI_MAX = 10


def rate_to_sapi(rate: float) -> int:
    """1.0 → 0; >1 faster (positive); <1 slower (negative). Each 1.0 of multiplier
    above/below maps across the SAPI range; in our 0.85–1.35 window this yields
    roughly -2..+4, with 1.18 ≈ +2."""
    r = vs.clamp_rate(rate)
    # 0.10 of multiplier ≈ 1 SAPI step.
    val = round((r - 1.0) / 0.10)
    return int(max(SAPI_MIN, min(SAPI_MAX, val)))


def describe(rate: float) -> str:
    s = rate_to_sapi(rate)
    if s > 0:
        return f"較快（rate {vs.clamp_rate(rate)} / SAPI +{s}）"
    if s < 0:
        return f"較慢（rate {vs.clamp_rate(rate)} / SAPI {s}）"
    return f"自然語速（rate {vs.clamp_rate(rate)} / SAPI 0）"
