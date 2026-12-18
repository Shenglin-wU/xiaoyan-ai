"""Local STT provider — faster-whisper, run in an ISOLATED venv via a subprocess
bridge so the heavy ML deps never enter the main `.venv` (step 1, voice STT).

`available()` is True only when the isolated engine is actually installed
(`runtime/voice_engines/whisper/.venv` + the worker script). When it is absent the
provider reports available()=False so `voice_input` falls through honestly — it
NEVER fabricates a transcript. A real transcription failure raises (the caller turns
that into an honest ok=False), never a fake text.
"""

from __future__ import annotations

import os
import tempfile

from app.logging_setup import get_logger
from app.voice.stt import whisper_bridge
from app.voice.stt.model_selection import current_selected_model
from app.voice.stt.base import STTProvider

logger = get_logger("app.voice.stt.local_provider")


def _suffix(filename: str, content_type: str) -> str:
    name = (filename or "").lower()
    for ext in (".webm", ".wav", ".ogg", ".mp3", ".m4a", ".flac", ".oga"):
        if name.endswith(ext):
            return ext
    ct = (content_type or "").lower()
    if "wav" in ct:
        return ".wav"
    if "ogg" in ct:
        return ".ogg"
    if "mpeg" in ct or "mp3" in ct:
        return ".mp3"
    return ".webm"   # browser MediaRecorder default


class LocalSTT(STTProvider):
    name = "local_stt"

    @property
    def enabled(self) -> bool:  # type: ignore[override]
        return whisper_bridge.engine_available()

    def available(self) -> bool:
        return whisper_bridge.engine_available()

    def transcribe(self, audio: bytes, *, language: str = "zh-TW",
                   filename: str = "audio.webm", content_type: str = "audio/webm") -> dict:
        if not audio:
            raise ValueError("empty audio")
        if not self.available():
            raise RuntimeError("local whisper engine not installed "
                               "(runtime/voice_engines/whisper/.venv)")
        tmp_path = ""
        try:
            with tempfile.NamedTemporaryFile(delete=False,
                                             suffix=_suffix(filename, content_type)) as fh:
                fh.write(audio)
                tmp_path = fh.name
            res = whisper_bridge.transcribe_file(tmp_path, language=language)
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        if not res.get("ok"):
            raise RuntimeError(f"whisper_failed:{res.get('error', 'unknown')}")
        text = (res.get("text") or "").strip()
        return {
            "content": text,
            "modality": "voice",
            "language": language,
            "confidence": 1.0 if text else 0.0,
            "source_device": "local_whisper",
            "provider": self.name,
            "detected_language": res.get("language"),
        }

    def capabilities(self) -> dict:
        ok = self.available()
        return {"provider": self.name, "available": ok, "enabled": ok,
                "engine": "faster-whisper", "model": current_selected_model(),
                "isolated_venv": True,
                "reason": ("可用：本機 Whisper（獨立環境）已安裝，可離線轉錄語音。" if ok else
                           "本機 Whisper 尚未安裝（runtime/voice_engines/whisper）；"
                           "未安裝時不會假裝聽到。")}
