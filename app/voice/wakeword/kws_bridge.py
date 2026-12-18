"""Bridge from the main app to the isolated sherpa-onnx KWS venv (wake-word block 1).

The heavy spotter engine lives in its own venv (`runtime/voice_engines/kws/.venv`)
so the main `.venv` stays light (CANONICAL_MODULES rule). This module resolves that
venv's python + the worker script and runs a wake-word detection as a SUBPROCESS,
returning the parsed JSON. It loads no native libs itself, so it is safe to import in
the main app and to unit-test (the subprocess call is the only side effect, injectable).

Honest: `engine_available()` is a pure on-disk check (venv python + worker + model +
keywords all present); a failure returns ``{"ok": False, "error": ...}`` and "detected"
is true ONLY when the spotter actually fired — never a faked wake.

This is the offline ENGINE component only. Always-on listening and wiring into the
Agent Core / standby session are deliberately NOT done here (later blocks).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Callable, Optional

from app import paths
from app.logging_setup import get_logger
from app.voice.wakeword import kws_models

logger = get_logger("app.voice.wakeword.kws_bridge")

_ENGINE_REL = Path("voice_engines") / "kws"


def model_for(name: str = "") -> kws_models.KwsModel:
    """The model that can hear the given name (default: the configured one).

    The model name used to be written out here AND in the setup script, which is
    how the product came to support only Chinese names: one copy could not know
    the other had a second model to choose from.
    """
    from app.voice import wake_names

    return kws_models.for_wake_word(name or wake_names.configured_name())
# The 「小言」keyword file is a repo artifact (lives beside this module), not in runtime/.
KEYWORDS_FILE = Path(__file__).resolve().parent / "kws_keywords.txt"


def _engine_root() -> Path:
    return paths.DATA_ROOT / _ENGINE_REL


def kws_python() -> Path:
    """Path to the isolated venv's python (env override for tests / custom installs)."""
    env = os.environ.get("XIAOYAN_KWS_PYTHON")
    if env:
        return Path(env)
    return _engine_root() / ".venv" / "Scripts" / "python.exe"


def worker_script() -> Path:
    """The worker script lives in the repo (app/), invoked BY the isolated venv."""
    return Path(__file__).resolve().parent / "kws_worker.py"


def model_dir(name: str = "") -> Path:
    """The KWS model directory for a name (default: the configured one).

    It always resolved the CONFIGURED name's model, so asking probe_wake_word
    about a different name loaded a model that could not tokenise it and returned
    a failure about the wrong thing. Override with XIAOYAN_KWS_MODEL_DIR for tests.
    """
    env = os.environ.get("XIAOYAN_KWS_MODEL_DIR")
    if env:
        return Path(env)
    return _engine_root() / "models" / model_for(name).name


def keywords_file() -> Path:
    env = os.environ.get("XIAOYAN_KWS_KEYWORDS")
    if env:
        return Path(env)
    return KEYWORDS_FILE


def engine_available() -> bool:
    """True if the isolated venv python, the worker, the model, and the keyword file
    are all present. Pure on-disk check — does NOT load the model or hit the network."""
    try:
        return (kws_python().is_file() and worker_script().is_file()
                and (model_dir() / "tokens.txt").is_file()
                and keywords_file().is_file())
    except Exception:  # noqa: BLE001
        return False


def detect_file(audio_path: str, *, threshold: float = 0.25, score: float = 2.0,
                timeout: float = 60.0,
                runner: Optional[Callable[..., Any]] = None) -> dict:
    """Run the spotter on an audio file in the isolated venv; return its JSON dict.

    {"ok": True, "detected": bool, "keywords": [...], "sample_rate": n} on success,
    else {"ok": False, "error": ...}. `runner` is injectable for unit tests."""
    if not engine_available():
        return {"ok": False, "error": "kws_engine_not_installed"}
    if not os.path.isfile(audio_path):
        return {"ok": False, "error": f"audio_not_found:{audio_path}"}
    cmd = [str(kws_python()), str(worker_script()),
           "--audio", str(audio_path),
           "--model-dir", str(model_dir()),
           "--keywords-file", str(keywords_file()),
           "--threshold", str(threshold),
           "--score", str(score)]
    run = runner or _default_runner
    try:
        out = run(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "detect_timeout"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"subprocess_error:{type(e).__name__}:{e}"}
    return _parse_output(out)


def live_command(wake_word: str, *, threshold: float = 0.25, score: float = 2.0,
                 capture_command: bool = False, audio_out_dir: str = "") -> list[str]:
    """Build the subprocess command for LIVE microphone wake-word listening with the
    user's chosen name as the wake word (tokenised dynamically by the worker — never a
    hard-coded 「小言」). The worker streams one JSON line per event (ready/listening/
    wake/error). With capture_command, it ALSO records the command utterance after each
    wake into audio_out_dir and emits a command_audio event (Stage 2 → whisper)."""
    cmd = [str(kws_python()), str(worker_script()),
           "--model-dir", str(model_dir(wake_word)),
           # Only the part the model can tokenise: 「小言 AI」 whole would fail on the
           # Latin half, so the spotter listens for 「小言」 — what is said out loud.
           "--listen", "--wake-word", kws_models.callable_part(wake_word),
           "--threshold", str(threshold), "--score", str(score)]
    if capture_command:
        cmd += ["--capture-command", "--audio-out-dir", audio_out_dir or "."]
    return cmd


def probe_wake_word(name: str, *, timeout: float = 60.0,
                    runner: Optional[Callable[..., Any]] = None) -> dict:
    """Honest pre-check before enabling background standby: can THIS name be tokenised into
    the model's pinyin keyword? Runs the worker's --self-test (builds the spotter, no mic).
    Returns {ok, tokens} or {ok: False, error} — e.g. a pure-digit/Latin name like 「01」
    can't be tokenised at all, so the UI can tell the user to pick a pronounceable
    name. A Latin name is fine — it loads the English model."""
    nm = (name or "").strip()
    if not nm:
        return {"ok": False, "error": "empty_wake_word"}
    if not live_available():
        return {"ok": False, "error": "kws_engine_not_installed"}
    cmd = [str(kws_python()), str(worker_script()), "--model-dir", str(model_dir(nm)),
           "--self-test", "--wake-word", kws_models.callable_part(nm)]
    run = runner or _default_runner
    try:
        out = run(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "probe_timeout"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"subprocess_error:{type(e).__name__}:{e}"}
    data = _parse_output(out)
    if data.get("event") == "ready":
        return {"ok": True, "tokens": data.get("tokens", "")}
    return {"ok": False, "error": data.get("error") or "tokenize_failed"}


def live_available() -> bool:
    """True if the live engine can plausibly run: the isolated venv python, the worker
    and the model are present. (Mic presence is reported honestly at runtime by the
    worker, not pre-checked here — there is no faked readiness.)"""
    try:
        return (kws_python().is_file() and worker_script().is_file()
                and (model_dir() / "tokens.txt").is_file())
    except Exception:  # noqa: BLE001
        return False


# Running the worker and reading its answer: the one copy (voice/worker_process.py).
from app.voice import worker_process  # noqa: E402

_default_runner = worker_process.run


_parse_output = worker_process.last_json
