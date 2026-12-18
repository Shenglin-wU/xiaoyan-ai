"""STT provider contract.

A provider turns audio into a transcript dict:
  {"content": str, "modality": "voice", "language": "zh-TW",
   "confidence": float, "source_device": str, "timestamp": str}
An unwired provider returns available()=False and raises on transcribe — it
never fabricates a transcript.
"""

from __future__ import annotations

from abc import ABC, abstractmethod


class STTProvider(ABC):
    name = "stt"
    enabled = False

    @abstractmethod
    def available(self) -> bool:
        ...

    @abstractmethod
    def transcribe(self, audio: bytes, *, language: str = "zh-TW") -> dict:
        ...

    def capabilities(self) -> dict:
        return {"provider": self.name, "available": self.available(), "enabled": self.enabled}
