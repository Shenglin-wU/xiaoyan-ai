"""TTS provider contract.

A provider synthesizes speakable_text (never the full display_text) into audio.
synthesize() writes a wav artifact and returns its path + size (audio bytes are
never returned to the LLM). An unwired provider returns available()=False.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class TTSProvider(ABC):
    name = "tts"
    enabled = False

    @abstractmethod
    def available(self) -> bool:
        ...

    @abstractmethod
    def synthesize(self, text: str, *, language: str = "zh-TW", rate: int = 0) -> dict:
        """Synthesize a full clause/sentence (never word-by-word) to a wav. `rate`
        is an optional SAPI-style speed (-10..10, 0=natural). Return
        {"artifact_path": str, "bytes": int} or raise on failure."""
        ...

    def capabilities(self) -> dict:
        return {"provider": self.name, "available": self.available(), "enabled": self.enabled}
