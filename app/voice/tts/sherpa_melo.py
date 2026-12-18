"""A natural voice that needs no network: MeloTTS (Chinese + English, MIT) run by
sherpa-onnx (Apache-2.0, already in requirements-voice for the speaker check), no torch.

The orb speaks with Microsoft's neural voice (edge-tts, online) and fell back straight
to Windows SAPI - robotic - whenever the network or the service failed (the service
refused edge-tts 7.2.8 for a day on 2026-10-14 and every reply went quiet or SAPI).
This sits between them once its model (vits-melo-tts-zh_en, 167 MB, k2-fsa/sherpa-onnx
releases) is installed - only through the confirm-gated offline_voice_install.

The model's lexicon is Simplified Chinese: text is converted first (OpenCC t2s) or every
Traditional character would be skipped silently. One model is loaded per process and
reused; synthesis is serialized.
"""

from __future__ import annotations

import json
import shutil
import tarfile
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Callable, Optional

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.voice.tts.sherpa_melo")

MODEL_NAME = "vits-melo-tts-zh_en"
MODEL_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{MODEL_NAME}.tar.bz2"
MODEL_MB = 167
SOURCE = "GitHub k2-fsa/sherpa-onnx（MeloTTS 中英語音，MIT／Apache-2.0）"
_NEEDED = ("model.onnx", "lexicon.txt", "tokens.txt")

_LOCK = threading.Lock()
_ENGINE: dict = {"tts": None}
_INSTALL = {"thread": None}


def model_dir() -> Path:
    import os

    # A model already on disk elsewhere (tests reuse one download; like XIAOYAN_MELO_PYTHON).
    override = os.environ.get("XIAOYAN_SHERPA_MELO_DIR")
    if override:
        return Path(override)
    return paths.DATA_ROOT / "voice_engines" / "sherpa_melo" / MODEL_NAME


def _status_path() -> Path:
    return paths.DATA_ROOT / "voice_engines" / "sherpa_melo" / "status.json"


def installed() -> bool:
    d = model_dir()
    return all((d / n).is_file() for n in _NEEDED)


def available() -> bool:
    if not installed():
        return False
    import importlib.util

    return importlib.util.find_spec("sherpa_onnx") is not None


def status() -> dict:
    try:
        return json.loads(_status_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state": "installed" if installed() else "not_installed"}


def _set_status(**values) -> None:
    from app.files import atomic

    atomic.write_text(_status_path(), json.dumps({**values, "at": time.time()}, ensure_ascii=False))


# --- speaking --------------------------------------------------------------------------
# Marks the model's lexicon does not know are skipped, and the pause with them: measured,
# 「；」 was dropped (sherpa-onnx: Ignore OOV). Said as the comma it does know.
_PAUSES = str.maketrans({"；": "，", "：": "，", ";": ",", "、": "，", "…": "，"})


def _simplified(text: str) -> str:
    from app.voice.providers.base import to_simplified

    # The one Traditional -> Simplified converter; without OpenCC the text comes back as it is.
    return to_simplified(text.translate(_PAUSES))


def _engine():
    if _ENGINE["tts"] is not None:
        return _ENGINE["tts"]
    import sherpa_onnx

    d = model_dir()
    fsts = ",".join(str(d / f) for f in ("phone.fst", "date.fst", "number.fst") if (d / f).is_file())
    config = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                model=str(d / "model.onnx"), lexicon=str(d / "lexicon.txt"), tokens=str(d / "tokens.txt"),
                dict_dir=str(d / "dict") if (d / "dict").is_dir() else ""),
            num_threads=2, provider="cpu"),
        rule_fsts=fsts, max_num_sentences=1)
    _ENGINE["tts"] = sherpa_onnx.OfflineTts(config)
    return _ENGINE["tts"]


def synthesize(text: str, out_path: Optional[str] = None, *, speed: float = 1.0) -> Optional[str]:
    """A wav of `text`, or None (not installed, nothing to say, or the engine failed)."""
    text = " ".join(str(text or "").split())
    if not text or not available():
        return None
    try:
        with _LOCK:
            audio = _engine().generate(_simplified(text), sid=0, speed=float(speed or 1.0))
        import numpy as np

        samples = np.asarray(audio.samples, dtype=np.float32)
        if samples.size == 0:
            return None
        out = out_path or tempfile.mktemp(prefix="xiaoyan_melo_", suffix=".wav")
        with wave.open(out, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(audio.sample_rate))
            w.writeframes((np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes())
        return out
    except Exception as exc:  # noqa: BLE001 - the next voice down takes over
        logger.info("offline voice failed: %s", type(exc).__name__)
        return None


# --- installing ------------------------------------------------------------------------
def _safe_extract(archive: Path, into: Path) -> None:
    """Extract only members that stay inside `into` (no absolute paths, no ..)."""
    root = into.resolve()
    with tarfile.open(archive, "r:bz2") as tar:
        members = []
        for m in tar.getmembers():
            target = (root / m.name).resolve()
            if not str(target).startswith(str(root)) or m.issym() or m.islnk():
                raise ValueError(f"unsafe member {m.name}")
            members.append(m)
        tar.extractall(root, members=members)


def install(*, fetch: Optional[Callable[[str, Path, Callable[[int, int], None]], None]] = None) -> dict:
    """Download, check and unpack the model (blocking). {ok, reason?}."""
    if installed():
        _set_status(state="installed")
        return {"ok": True, "already": True}
    base = model_dir().parent
    base.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="melo_", dir=str(base)))
    archive = work / f"{MODEL_NAME}.tar.bz2"

    def progress(done: int, total: int) -> None:
        _set_status(state="downloading", done_mb=round(done / 1e6, 1), total_mb=round(total / 1e6, 1))

    try:
        (fetch or _download)(MODEL_URL, archive, progress)
        size_mb = archive.stat().st_size / 1e6
        if size_mb < MODEL_MB * 0.8:
            raise ValueError(f"download too small: {size_mb:.0f} MB")
        _set_status(state="unpacking")
        _safe_extract(archive, work)
        unpacked = work / MODEL_NAME
        if not all((unpacked / n).is_file() for n in _NEEDED):
            raise ValueError("model files missing after unpacking")
        if model_dir().exists():
            shutil.rmtree(model_dir())
        shutil.move(str(unpacked), str(model_dir()))
        _set_status(state="installed")
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001 - said in the status, nothing half-installed is kept
        _set_status(state="failed", reason=f"{type(exc).__name__}: {exc}"[:200])
        return {"ok": False, "reason": f"{type(exc).__name__}"}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _download(url: str, to: Path, progress: Callable[[int, int], None]) -> None:
    from app.files import download

    download.to_file(url, to, progress, expected_bytes=MODEL_MB * 1_000_000)


def install_in_background() -> bool:
    """Start install() in a thread unless one is running. False when already running."""
    t = _INSTALL["thread"]
    if t is not None and t.is_alive():
        return False
    _set_status(state="downloading", done_mb=0, total_mb=MODEL_MB)
    t = threading.Thread(target=install, name="xiaoyan-offline-voice-install", daemon=True)
    _INSTALL["thread"] = t
    t.start()
    return True
