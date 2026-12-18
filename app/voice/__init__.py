"""Voice layer — abstracted STT / TTS / wake-word providers.

Same Agent Core for text and voice (開發指令 §8-10): a voice utterance becomes
the same InboundMessage and runs through the identical loop. Providers are
abstracted so a backend can be swapped without touching the core. Unfinished
providers report enabled=False and refuse honestly — they never fake a
transcription or a spoken reply.

Desktop voice uses Gemini cloud STT and races it against the isolated local
Whisper fallback. Browser-upload STT uses the local provider contract. TTS is
selected independently, so changing the conversation brain never changes the
microphone or speaking voice.
"""

from __future__ import annotations

from typing import Optional


def select_tts():
    """Return the best available TTS provider, or None.

    Single selection path: the pluggable registry picks by priority
    CosyVoice → GPT-SoVITS → Windows SAPI (fallback). SAPI is always last so 小言
    can speak offline even with no GPU / neural backend."""
    from app.voice import tts_provider_registry

    return tts_provider_registry.select()


def select_stt():
    """Return the best available STT provider, or None.

    This selector serves uploaded/browser audio. The always-listening desktop
    orb owns its low-latency cloud/local race in ``voice_native``. Returns None
    when no engine is present; it never fabricates text.

    It used to consider ONLY the local Whisper engine, which is not installed, so
    /api/capabilities reported voice_input unavailable and 小言 told its owner
    「語音輸入尚未穩定啟用」 - while /api/voice/transcribe, which asks the registry,
    transcribed a .wav in 1.15s through Gemini. Two selectors, one of them stale.
    The registry is the one that knows what is actually installed.
    """
    from app.voice.stt import registry

    for provider in registry.available_providers():
        return provider
    return None


def status() -> dict:
    tts = select_tts()
    stt = select_stt()
    from app.voice import tts_provider_registry
    from app.voice.wakeword import default_detector

    return {
        "tts": {"available": tts is not None, "provider": tts.name if tts else None},
        "tts_providers": tts_provider_registry.status(),
        "stt": {"available": stt is not None, "provider": stt.name if stt else None},
        "wakeword": default_detector().capabilities(),
    }
