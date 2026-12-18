"""Privacy-safe physical voice field sample recorder.

This module records only timings and coarse result codes for real desktop-orb
tests.  It never stores audio, transcripts, prompts, account data, URLs, or
file paths.  The caller must explicitly confirm that the sample came from a
real physical microphone.
"""

from __future__ import annotations

from typing import Any

from app.voice import latency_metrics


CAPTURE_MODE = "physical_mic"
SOURCE = "field_operator"


def _positive_ms(value: Any, *, field: str, required: bool) -> float | None:
    if value is None:
        if required:
            raise ValueError(f"{field}_required")
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field}_invalid") from exc
    if number < 0:
        raise ValueError(f"{field}_negative")
    return round(number, 1)


def _safe_reason(value: str, *, default: str = "ok") -> str:
    text = str(value or "").strip().lower()
    cleaned = "".join(ch for ch in text if ch.isalnum() or ch in {"_", "-", ":"})
    return (cleaned or default)[:60]


def record_physical_voice_sample(
    *,
    recognition_success: bool,
    speech_end_to_text_ms: float,
    response_to_tts_ms: float | None = None,
    text_to_response_ms: float | None = None,
    recognition_reason: str = "ok",
    response_success: bool = True,
    response_reason: str = "ok",
    confirm_physical_mic: bool = False,
) -> dict[str, Any]:
    """Record one real voice field-test sample.

    ``speech_end_to_text_ms`` is required because formal voice recognition
    evidence must prove how long it took to show the recognized text after the
    speaker finished.  ``response_to_tts_ms`` is optional; when present it also
    counts toward the formal TTS-start gate.
    """
    if not confirm_physical_mic:
        raise ValueError("physical_mic_confirmation_required")
    speech_ms = _positive_ms(
        speech_end_to_text_ms,
        field="speech_end_to_text_ms",
        required=True,
    )
    tts_ms = _positive_ms(
        response_to_tts_ms,
        field="response_to_tts_ms",
        required=False,
    )
    response_ms = _positive_ms(
        text_to_response_ms,
        field="text_to_response_ms",
        required=False,
    )
    latency_metrics.record_recognition(
        success=bool(recognition_success),
        timing={"queue_wait_s": 0.0, "stt_elapsed_s": (speech_ms or 0.0) / 1000.0},
        source=SOURCE,
        reason=_safe_reason(recognition_reason, default=("ok" if recognition_success else "failed")),
        capture_mode=CAPTURE_MODE,
    )
    if tts_ms is not None or response_ms is not None or not response_success:
        latency_metrics.record_response(
            text_to_response_ms=response_ms,
            response_to_tts_ms=tts_ms,
            success=bool(response_success),
            capture_mode=CAPTURE_MODE,
            reason=_safe_reason(response_reason, default=("ok" if response_success else "failed")),
        )
    voice_summary = latency_metrics.summary()
    response_summary = latency_metrics.response_summary()
    return {
        "recorded": True,
        "capture_mode": CAPTURE_MODE,
        "recognition_count": voice_summary.get("recognition_count"),
        "physical_tts_start_samples": response_summary.get("physical_tts_start_samples"),
        "privacy": "timings_and_reason_codes_only_no_audio_no_transcripts_no_accounts_no_paths",
    }
