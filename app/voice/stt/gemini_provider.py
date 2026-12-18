"""Gemini cloud STT adapter for the shared STT provider contract.

The mature transport stays in ``app.orb.cloud_stt`` for compatibility. This
adapter gives the desktop voice runtime one provider boundary without creating
a second cloud transcription implementation.
"""

from __future__ import annotations

from typing import Any

from app.orb import cloud_stt as _backend
from app.voice.stt.base import STTProvider


def _configured_wake_name() -> str:
    """The name the owner actually set, or the default."""
    try:
        from app.voice import runtime as voice_runtime

        return str(voice_runtime.settings().get("wakeword") or "").strip()
    except Exception:  # noqa: BLE001 - a missing setting must not block transcription
        return ""


class GeminiCloudSTT(STTProvider):
    name = "gemini_cloud_stt"
    enabled = True

    def available(self) -> bool:
        return _backend.available()

    def transcribe(self, audio: Any, *, language: str = "zh-TW", **kwargs) -> dict:
        # Gemini audio understanding is a compatibility adapter; its backend
        # prompt already constrains zh-TW/en and has no language argument.
        #
        # The wake name is the one word that MUST come back right, and the backend
        # prompt has a hint for it that this path never filled in: 小言 came back as
        # 小雅 - a homophone - so the utterance would not have woken anything.
        kwargs.setdefault("wake_name", _configured_wake_name())
        return _backend.transcribe(audio, **kwargs)

    def reset_connection(self) -> None:
        _backend.reset_connection()


_DEFAULT = GeminiCloudSTT()


def enabled() -> bool:
    return _backend.enabled()


def available() -> bool:
    return _DEFAULT.available()


def transcribe(audio: Any, *, language: str = "zh-TW", **kwargs) -> dict:
    return _DEFAULT.transcribe(audio, language=language, **kwargs)


def reset_connection() -> None:
    _DEFAULT.reset_connection()
