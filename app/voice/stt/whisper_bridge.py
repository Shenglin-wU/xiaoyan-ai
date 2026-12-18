"""Bridge from the main app to the isolated faster-whisper venv (local STT, step 1).

The heavy STT engine lives in its own venv (`runtime/voice_engines/whisper/.venv`)
so the main `.venv` stays light (CANONICAL_MODULES rule). This module resolves that
venv's python + the worker script and runs a transcription as a SUBPROCESS, returning
the parsed JSON. It loads no ML libs itself, so it is safe to import in the main app
and to unit-test (the subprocess call is the only side effect, and it is injectable).

Honest: `engine_available()` is a pure on-disk check (venv python + worker exist); a
transcription failure returns ``{"ok": False, "error": ...}`` — never a faked text.
"""

from __future__ import annotations

import os
import sys
import subprocess
from pathlib import Path
from typing import Any, Callable, Optional

from app import paths
from app.logging_setup import get_logger
from app.voice.stt.model_selection import select_whisper_model

logger = get_logger("app.voice.stt.whisper_bridge")

# Offline fallback quality scales with the current device instead of forcing the
# smallest model on every computer. An environment override remains available.
DEFAULT_MODEL = "small"
_ENGINE_REL = Path("voice_engines") / "whisper"


def _engine_root() -> Path:
    return paths.DATA_ROOT / _ENGINE_REL


def whisper_python() -> Path:
    """The interpreter that runs the worker (env override for tests / custom installs).

    An isolated venv is preferred, but nothing ever created one: no installer called
    setup_whisper_stt.py, so local_stt reported unavailable on every machine while the
    desktop orb happily transcribed with faster-whisper from the main environment. Two
    installations of the same engine, one of them never installed.

    So when there is no isolated venv, run the worker with the CURRENT interpreter,
    which requirements-voice.txt has already equipped. Same engine, one install.
    """
    env = os.environ.get("XIAOYAN_WHISPER_PYTHON")
    if env:
        return Path(env)
    isolated = _engine_root() / ".venv" / "Scripts" / "python.exe"
    if isolated.is_file():
        return isolated
    return Path(sys.executable)


def worker_script() -> Path:
    """The worker script lives in the repo (app/), invoked BY the isolated venv."""
    return Path(__file__).resolve().parent / "whisper_worker.py"


def hf_home() -> Path:
    """Isolated model cache, kept under the engine dir (never the user's home).
    Override with XIAOYAN_WHISPER_HF_HOME (used by tests that run against the real
    install while DATA_ROOT is redirected to a temp dir)."""
    env = os.environ.get("XIAOYAN_WHISPER_HF_HOME")
    if env:
        return Path(env)
    isolated = _engine_root() / "models"
    if isolated.is_dir():
        return isolated
    # The shared cache the voice installer fills and the orb reads. Pointing here
    # instead of at an empty private folder means one download serves both.
    return paths.DATA_ROOT / "whisper_models"


def engine_available() -> bool:
    """True if an interpreter that can actually transcribe is present.

    Pure on-disk check — does NOT load the model or hit the network.

    Three cases, and they do not share one rule. An explicit
    XIAOYAN_WHISPER_PYTHON means the caller has prepared an environment and is
    telling us so; second-guessing it broke that contract. An isolated venv is a
    full install by construction. The shared fallback is the only one that has to
    prove itself, because faster_whisper being importable says nothing about
    whether a model was ever downloaded — and claiming a local engine that then
    reaches for the network is the opposite of an offline path.
    """
    try:
        if not worker_script().is_file():
            return False
        if os.environ.get("XIAOYAN_WHISPER_PYTHON"):
            return whisper_python().is_file()
        if _engine_root().joinpath(".venv", "Scripts", "python.exe").is_file():
            return True
        import importlib.util

        if importlib.util.find_spec("faster_whisper") is None:
            return False
        return _model_downloaded()
    except Exception:  # noqa: BLE001
        return False


def _model_downloaded() -> bool:
    """A model directory with real content in it.

    An interrupted download leaves the folder behind, so the folder existing is
    not the question. Which model is deliberately not checked here: choosing one
    goes through model_selection, which asks engine_available, and that would be
    a loop.
    """
    cache = hf_home()
    if not cache.is_dir():
        return False
    for model in cache.glob("models--*"):
        snapshots = model / "snapshots"
        if any(snapshots.glob("*/*")) if snapshots.is_dir() else False:
            return True
    return False


def transcribe_file(audio_path: str, *, language: str = "zh", model: Optional[str] = None,
                    timeout: float = 120.0,
                    runner: Optional[Callable[..., Any]] = None) -> dict:
    """Run the worker on an audio file in the isolated venv; return its JSON dict.

    {"ok": True, "text", "language", "duration"} on success, else {"ok": False,
    "error"}. `runner` is injectable for unit tests (defaults to subprocess.run)."""
    if not engine_available():
        return {"ok": False, "error": "whisper_engine_not_installed"}
    if not os.path.isfile(audio_path):
        return {"ok": False, "error": f"audio_not_found:{audio_path}"}
    cmd = [str(whisper_python()), str(worker_script()),
           "--audio", str(audio_path),
           "--language", language or "zh",
           "--model", model or select_whisper_model(),
           "--hf-home", str(hf_home())]
    run = runner or _default_runner
    try:
        out = run(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "transcribe_timeout"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"subprocess_error:{type(e).__name__}:{e}"}
    return _parse_output(out)


def transcribe_segments(audio_path: str, *, language: str = "zh", timeout: float = 900.0,
                        runner: Optional[Callable[..., Any]] = None, words: bool = False) -> dict:
    """Like transcribe_file, with each line's start and end: {"ok", "segments": [[s, e, text]]}."""
    if not engine_available():
        return {"ok": False, "error": "whisper_engine_not_installed"}
    if not os.path.isfile(audio_path):
        return {"ok": False, "error": f"audio_not_found:{audio_path}"}
    cmd = [str(whisper_python()), str(worker_script()), "--audio", str(audio_path),
           "--language", language or "zh", "--model", select_whisper_model(),
           "--hf-home", str(hf_home()), "--segments"] + (["--words"] if words else [])
    try:
        out = (runner or _default_runner)(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "transcribe_timeout"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"subprocess_error:{type(e).__name__}:{e}"}
    return _parse_output(out)


# Running the worker and reading its answer: the one copy (voice/worker_process.py).
from app.voice import worker_process  # noqa: E402

_default_runner = worker_process.run


_parse_output = worker_process.last_json
