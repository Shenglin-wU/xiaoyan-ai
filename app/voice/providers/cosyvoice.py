"""CosyVoice 2 / CosyVoice 3 provider (開發指令 §五) — high-quality local neural TTS.

License (verified against the projects' files/cards): code Apache-2.0; pretrained
weights Apache-2.0 — commercial use of BOTH code and weights is PERMITTED. This is
the preferred high-quality voice when its dependencies + model weights are present.

This provider is REAL but lazy + honest: it imports CosyVoice and loads the model
only when `available()` is true (package importable AND a weights directory is
configured via XIAOYAN_COSYVOICE_MODEL or a known pretrained_models path). When
those are absent it reports available()=False with a precise reason so the registry
falls through to GPT-SoVITS → Windows SAPI — it never fakes audio.

Traditional-Chinese input is normalised 繁→簡 (OpenCC) before synthesis, because
CosyVoice is trained on Simplified Chinese; pronunciation is unchanged.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterator, Optional

from app import paths
from app.logging_setup import get_logger
from app.voice.providers.base import TTSProvider, to_simplified

logger = get_logger("app.voice.providers.cosyvoice")

_MODEL_ENV = "XIAOYAN_COSYVOICE_MODEL"
# Common local locations a user would place the weights in (relative to project root).
_DEFAULT_DIRS = ("pretrained_models/CosyVoice2-0.5B",
                 "pretrained_models/Fun-CosyVoice3-0.5B-2512",
                 "pretrained_models/CosyVoice-300M")


def _model_dir() -> Optional[Path]:
    env = os.environ.get(_MODEL_ENV)
    if env and Path(env).is_dir():
        return Path(env)
    try:
        root = paths.PROJECT_ROOT
    except Exception:  # noqa: BLE001
        root = Path.cwd()
    for rel in _DEFAULT_DIRS:
        p = Path(root) / rel
        if p.is_dir():
            return p
    return None


def _package_importable() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("cosyvoice") is not None
    except Exception:  # noqa: BLE001
        return False


class CosyVoiceTTS(TTSProvider):
    name = "cosyvoice"
    enabled = True
    priority = 30           # highest — preferred quality
    requires_gpu = True     # runs on CPU but realistically needs a GPU for latency
    supports_streaming = True
    license_code = "Apache-2.0"
    license_weights = "Apache-2.0 (commercial use permitted)"

    _model: Any = None

    def available(self) -> bool:
        return _package_importable() and _model_dir() is not None

    def diagnose(self) -> dict:
        d = super().diagnose()
        d.update({"package_installed": _package_importable(),
                  "model_dir": str(_model_dir() or ""),
                  "reason": "ok" if self.available() else (
                      "package_not_installed" if not _package_importable()
                      else "model_weights_not_found")})
        return d

    def _load(self) -> Any:
        if CosyVoiceTTS._model is not None:
            return CosyVoiceTTS._model
        mdir = str(_model_dir())
        try:                                            # CosyVoice 2 / 3 entry point
            from cosyvoice.cli.cosyvoice import CosyVoice2  # type: ignore

            CosyVoiceTTS._model = CosyVoice2(mdir)
        except Exception:  # noqa: BLE001 — fall back to the v1 class name
            from cosyvoice.cli.cosyvoice import CosyVoice  # type: ignore

            CosyVoiceTTS._model = CosyVoice(mdir)
        return CosyVoiceTTS._model

    def _save_wav(self, speech: Any, sample_rate: int) -> dict:
        paths.ensure_dirs()
        import datetime

        import torchaudio  # type: ignore

        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        out = paths.ARTIFACTS_PATH / f"tts_cosy_{stamp}.wav"
        torchaudio.save(str(out), speech, sample_rate)
        return {"artifact_path": str(out), "bytes": out.stat().st_size,
                "provider": self.name, "rate": 0}

    def synthesize(self, text: str, *, language: str = "zh-TW", rate: int = 0,
                   emotion: str = "neutral", speed: Optional[float] = None,
                   volume: Optional[float] = None) -> dict:
        if not self.available():
            raise RuntimeError("cosyvoice_unavailable")
        model = self._load()
        src = to_simplified(text)
        # Natural-language instruction carries emotion + speed (CosyVoice honours these).
        instruct = self._instruction(emotion, speed)
        chunks = []
        try:
            it = (model.inference_instruct2(src, instruct, stream=False)
                  if hasattr(model, "inference_instruct2")
                  else model.inference_sft(src, "中文女", stream=False))
            for seg in it:
                chunks.append(seg["tts_speech"])
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"cosyvoice_synthesis_failed:{type(e).__name__}") from e
        if not chunks:
            raise RuntimeError("cosyvoice_no_audio")
        import torch  # type: ignore

        speech = torch.cat(chunks, dim=1)
        sr = int(getattr(model, "sample_rate", 24000))
        return self._save_wav(speech, sr)

    def synthesize_stream(self, text: str, **kwargs: Any) -> Iterator[bytes]:
        if not self.available():
            raise RuntimeError("cosyvoice_unavailable")
        model = self._load()
        src = to_simplified(text)
        instruct = self._instruction(kwargs.get("emotion", "neutral"), kwargs.get("speed"))
        import io

        import torchaudio  # type: ignore
        it = (model.inference_instruct2(src, instruct, stream=True)
              if hasattr(model, "inference_instruct2")
              else model.inference_sft(src, "中文女", stream=True))
        sr = int(getattr(model, "sample_rate", 24000))
        for seg in it:
            buf = io.BytesIO()
            torchaudio.save(buf, seg["tts_speech"], sr, format="wav")
            yield buf.getvalue()

    @staticmethod
    def _instruction(emotion: str, speed: Optional[float]) -> str:
        tone = {"happy": "用開心活潑的語氣", "friendly": "用親切自然的語氣",
                "urgent": "用清楚明快的語氣", "serious": "用沉穩正式的語氣",
                "neutral": "用自然的語氣"}.get(emotion or "neutral", "用自然的語氣")
        pace = ""
        if speed and speed >= 1.15:
            pace = "，語速稍快"
        elif speed and speed <= 0.95:
            pace = "，語速放慢"
        return f"{tone}說這句話{pace}。"
