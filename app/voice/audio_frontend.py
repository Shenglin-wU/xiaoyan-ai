"""Conservative microphone preprocessing shared by STT entry points.

This module deliberately does not perform aggressive denoising: speech
recognizers tolerate room noise better than clipped or over-filtered speech.
It removes steady DC offset and applies bounded gain only to quiet captures.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AudioFrontendResult:
    audio: Any
    input_peak: float
    output_peak: float
    dc_offset: float
    gain: float
    changed: bool


def prepare_for_stt(audio: Any, *, peak: float = 0.0,
                    target_peak: float = 0.06) -> AudioFrontendResult:
    """Remove DC offset and normalize a quiet float-array capture safely.

    Non-array inputs are returned unchanged. Captures already at a useful
    level keep object identity unless a meaningful DC offset was removed;
    this preserves the established desktop voice behavior.
    """
    supplied_peak = max(0.0, float(peak or 0.0))
    try:
        size = int(audio.size)
        if size <= 0:
            raise ValueError("empty")
        dc_offset = float(audio.mean())
        measured_peak = float(abs(audio).max())
    except (AttributeError, TypeError, ValueError):
        return AudioFrontendResult(
            audio=audio,
            input_peak=supplied_peak,
            output_peak=supplied_peak,
            dc_offset=0.0,
            gain=1.0,
            changed=False,
        )

    input_peak = supplied_peak or measured_peak
    # Ignore sub-percent offsets so normal microphone captures are untouched.
    remove_dc = abs(dc_offset) >= 0.001
    working = audio - dc_offset if remove_dc else audio
    working_peak = float(abs(working).max())

    gain = 1.0
    if 0.0 < input_peak < 0.04 and working_peak > 0.0:
        target = max(0.04, min(0.09, float(target_peak or 0.06)))
        gain = min(4.0, max(1.0, target / max(input_peak, 0.001)))

    if not remove_dc and gain == 1.0:
        return AudioFrontendResult(
            audio=audio,
            input_peak=input_peak,
            output_peak=measured_peak,
            dc_offset=dc_offset,
            gain=1.0,
            changed=False,
        )

    try:
        processed = (working * gain).clip(-1.0, 1.0)
        output_peak = float(abs(processed).max())
    except (AttributeError, TypeError, ValueError):
        processed = audio
        output_peak = measured_peak
        gain = 1.0
        remove_dc = False
    return AudioFrontendResult(
        audio=processed,
        input_peak=input_peak,
        output_peak=output_peak,
        dc_offset=dc_offset,
        gain=gain,
        changed=bool(remove_dc or gain != 1.0),
    )
