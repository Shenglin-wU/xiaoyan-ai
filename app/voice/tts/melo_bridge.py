"""Bridge from the main app to the isolated MeloTTS venv (voice stage 2 — speak).

The heavy neural-TTS engine lives in its own venv (`runtime/voice_engines/melotts/.venv`)
so the main `.venv` stays light (CANONICAL_MODULES rule: no torch/transformers in the
main env). This module resolves that venv's python + the worker script and runs a
synthesis as a SUBPROCESS, returning the parsed JSON. It loads no ML libs itself, so it
is safe to import in the main app and to unit-test (the subprocess call is the only side
effect, and it is injectable).

Honest: `engine_available()` is a pure on-disk check (venv python + worker exist); a
synthesis failure returns ``{"ok": False, "error": ...}`` — never a faked wav.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Callable, Optional

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.voice.tts.melo_bridge")

_ENGINE_REL = Path("voice_engines") / "melotts"


def _engine_root() -> Path:
    return paths.DATA_ROOT / _ENGINE_REL


def melo_python() -> Path:
    """Path to the isolated venv's python (env override for tests / custom installs)."""
    env = os.environ.get("XIAOYAN_MELO_PYTHON")
    if env:
        return Path(env)
    return _engine_root() / ".venv" / "Scripts" / "python.exe"


def worker_script() -> Path:
    """The worker script lives in the repo (app/), invoked BY the isolated venv."""
    return Path(__file__).resolve().parent / "melo_worker.py"


def hf_home() -> Path:
    """Isolated model cache, kept under the engine dir (never the user's home).
    Override with XIAOYAN_MELO_HF_HOME (used by tests against the real install)."""
    env = os.environ.get("XIAOYAN_MELO_HF_HOME")
    if env:
        return Path(env)
    return _engine_root() / "models"


def engine_available() -> bool:
    """True if the isolated venv python and the worker script are both present.
    Pure on-disk check — does NOT load the model or hit the network."""
    try:
        return melo_python().is_file() and worker_script().is_file()
    except Exception:  # noqa: BLE001
        return False


def synthesize_file(text: str, out_path: str, *, language: str = "ZH",
                    speed: float = 1.0, speaker: str = "",
                    timeout: float = 180.0,
                    runner: Optional[Callable[..., Any]] = None) -> dict:
    """Run the worker to synthesize `text` to `out_path` in the isolated venv.

    {"ok": True, "out", "bytes", "language", "speed"} on success, else
    {"ok": False, "error"}. `runner` is injectable for unit tests."""
    if not engine_available():
        return {"ok": False, "error": "melotts_engine_not_installed"}
    if not (text or "").strip():
        return {"ok": False, "error": "empty_text"}
    cmd = [str(melo_python()), str(worker_script()),
           "--text", text,
           "--out", str(out_path),
           "--language", language or "ZH",
           "--speed", str(speed),
           "--hf-home", str(hf_home())]
    if speaker:
        cmd += ["--speaker", speaker]
    run = runner or _default_runner
    try:
        out = run(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "synthesize_timeout"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"subprocess_error:{type(e).__name__}:{e}"}
    return _parse_output(out)


# Running the worker and reading its answer: the one copy (voice/worker_process.py).
from app.voice import worker_process  # noqa: E402

_default_runner = worker_process.run


def _parse_output(out: str) -> dict:
    """Parse the worker's JSON. MeloTTS prints progress lines before the result, so we
    scan from the LAST line backwards for the first one that parses as a JSON dict."""
    lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
    if not lines:
        return {"ok": False, "error": "empty_worker_output"}
    for ln in reversed(lines):
        try:
            data = json.loads(ln)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(data, dict) and "ok" in data:
            return data
    return {"ok": False, "error": "bad_worker_output", "raw": lines[-1][:200]}
