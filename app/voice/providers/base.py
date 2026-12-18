"""Pluggable TTS provider contract (開發指令 §五).

A provider turns a FULL clause/sentence of speakable text into audio (never
word-by-word, never the raw display_text / markdown / URLs). It exposes:

  available()      honest capability check (deps + weights + platform present)
  diagnose()       what is/ isn't ready, and why (for the UI / status endpoint)
  synthesize()     one clause → a wav artifact (path + size; bytes never returned
                   to the LLM), accepting rate / emotion / speed / volume hints
                   that high-quality backends honour and simple ones may ignore
  synthesize_stream()  optional: yield audio chunks for low first-packet latency

Traditional Chinese note: CosyVoice / GPT-SoVITS are trained on Simplified
Chinese and mishandle raw 繁體 input, so providers normalise text 繁→簡 with
OpenCC before synthesis when available (pronunciation is identical; only the
input encoding matters). SAPI handles 繁體 natively and skips this.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Iterator, Optional


def to_simplified(text: str) -> str:
    """繁→簡 via OpenCC when installed; otherwise return the text unchanged
    (honest — never claims a conversion it didn't do)."""
    try:
        return _t2s().convert(text or "")
    except Exception:  # noqa: BLE001
        return text or ""


_T2S: list = []


def _t2s():
    """The converter, built once (it was rebuilt for every sentence spoken)."""
    if not _T2S:
        import opencc  # type: ignore

        _T2S.append(opencc.OpenCC("t2s"))
    return _T2S[0]


class TTSProvider(ABC):
    name = "tts"
    enabled = False
    # Higher wins when several providers are available. CosyVoice > GPT-SoVITS > SAPI.
    priority = 0
    requires_gpu = False
    supports_streaming = False
    # License facts surfaced in diagnose() so the UI can show them honestly
    # (verified against the projects' LICENSE files / model cards).
    license_code = ""
    license_weights = ""

    @abstractmethod
    def available(self) -> bool:
        ...

    @abstractmethod
    def synthesize(self, text: str, *, language: str = "zh-TW", rate: int = 0,
                   emotion: str = "neutral", speed: Optional[float] = None,
                   volume: Optional[float] = None) -> dict:
        """Synthesize one full clause to a wav. Return
        {"artifact_path": str, "bytes": int, "provider": str, "rate": int} or
        raise on failure. Unknown hints (emotion/speed/volume) may be ignored by
        simple backends."""
        ...

    def synthesize_stream(self, text: str, **kwargs: Any) -> Iterator[bytes]:
        """Optional low-latency streaming. Default: not supported (the manager
        falls back to per-clause synthesize). Override in streaming backends."""
        raise NotImplementedError(f"{self.name} does not support streaming")

    def diagnose(self) -> dict:
        return {"provider": self.name, "available": self.available(),
                "enabled": self.enabled, "priority": self.priority,
                "requires_gpu": self.requires_gpu,
                "supports_streaming": self.supports_streaming,
                "license_code": self.license_code,
                "license_weights": self.license_weights}

    def capabilities(self) -> dict:
        return self.diagnose()
