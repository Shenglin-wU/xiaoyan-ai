"""Bridge to the image AI engine (GFPGAN face restore, Real-ESRGAN enlarging).

The engine needs PyTorch and ~500 MB of model weights, so it lives in its own
environment under the data root (`image_engines/ai`), installed only when someone
asks for it - the main install stays light (CANONICAL_MODULES: no heavy ML in the
main .venv). This module loads no ML library: it runs `image_ai_worker.py` with the
engine's interpreter and reads one JSON line back. A failure is reported as such,
never as a finished picture.

The versions are the ones measured to work together on CPU on the owner's machine
(torch 2.1 CPU / torchvision 0.16 still ship `functional_tensor`, which basicsr 1.4.2
imports; newer torchvision removed it and basicsr fails to import).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from app import paths

TORCH = ["torch==2.1.0", "torchvision==0.16.0"]
TORCH_INDEX = "https://download.pytorch.org/whl/cpu"
PACKAGES = ["numpy==1.26.4", "opencv-python-headless==4.10.0.84", "pillow>=10",
            "basicsr==1.4.2", "facexlib==0.3.0", "gfpgan==1.3.8", "realesrgan==0.3.0"]
_ENGINE_REL = Path("image_engines") / "ai"


def engine_root() -> Path:
    return paths.DATA_ROOT / _ENGINE_REL


def engine_python() -> Path:
    env = os.environ.get("XIAOYAN_IMAGE_AI_PYTHON", "").strip()
    if env:
        return Path(env)
    return engine_root() / ".venv" / "Scripts" / "python.exe"


def models_dir() -> Path:
    env = os.environ.get("XIAOYAN_IMAGE_AI_MODELS", "").strip()
    folder = Path(env) if env else engine_root() / "models"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _ready_stamp() -> Path:
    return engine_root() / ".ready"


def available() -> bool:
    """Installed and checked: the interpreter exists and the import check passed."""
    if os.environ.get("XIAOYAN_IMAGE_AI_PYTHON", "").strip():
        return engine_python().is_file()
    return engine_python().is_file() and _ready_stamp().is_file()


def worker_script() -> Path:
    return Path(__file__).resolve().parent / "image_ai_worker.py"


def run(task: str, src: Path, out: Path, options: dict, *, timeout: float = 3600.0,
        runner: Optional[Callable] = None) -> dict:
    """Run one task in the engine; {"ok": ...} from the worker, or why it failed."""
    if not available():
        return {"ok": False, "error": "engine_not_installed"}
    cmd = [str(engine_python()), "-X", "utf8", str(worker_script()), "--task", task,
           "--input", str(src), "--output", str(out), "--models", str(models_dir()),
           "--options", json.dumps(options, ensure_ascii=False)]
    try:
        text = (runner or _default_runner)(cmd, timeout, models_dir())
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"worker_failed:{type(exc).__name__}:{str(exc)[:160]}"}
    line = next((ln for ln in reversed((text or "").splitlines()) if ln.strip().startswith("{")), "")
    try:
        data = json.loads(line)
    except ValueError:
        return {"ok": False, "error": "bad_worker_output", "raw": (text or "")[-300:]}
    return data if isinstance(data, dict) else {"ok": False, "error": "bad_worker_output"}


def _default_runner(cmd: list[str], timeout: float, cwd: Path) -> str:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    # GFPGAN and facexlib fetch their helper weights into ./gfpgan/weights: run in the
    # models folder so every download stays inside the engine.
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, env=env, cwd=str(cwd),
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode != 0 and "{" not in (proc.stdout or ""):
        raise RuntimeError((proc.stderr or "worker_failed").strip()[-200:])
    return proc.stdout or ""


# ── installing (on request; runs in the background) ─────────────────────────

def status_file() -> Path:
    return engine_root() / "install_status.json"


def install_status() -> dict:
    try:
        data = json.loads(status_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if available():
        return {"state": "ready"}
    state = data.get("state") or "not_installed"
    # A run that stopped writing for an hour died (machine slept, process killed). One
    # step is one pip call with no writes in between; on a slow line it can take long.
    if state == "running" and time.time() - float(data.get("updated") or 0) > 3600:
        state = "failed"
        data["error"] = data.get("error") or "stalled"
    return {**data, "state": state}


def _write_status(**fields) -> None:
    root = engine_root()
    root.mkdir(parents=True, exist_ok=True)
    fields["updated"] = time.time()
    status_file().write_text(json.dumps(fields, ensure_ascii=False), encoding="utf-8")


def start_install(launcher: Optional[Callable] = None) -> dict:
    """Begin installing in a separate process; returns at once."""
    current = install_status()
    if current["state"] in ("ready", "running"):
        return current
    _write_status(state="running", step="準備中", started=time.time())
    cmd = [sys.executable, "-X", "utf8", "-m", "app.media.image_ai", "--install"]
    if launcher is not None:
        launcher(cmd)
    else:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(cmd, cwd=str(paths.PROJECT_ROOT), creationflags=flags,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    return install_status()


def install(pip_runner: Optional[Callable] = None) -> bool:
    """Create the engine environment and install the pinned packages, step by step."""
    run_ = pip_runner or (lambda args: subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=3600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
    root = engine_root()
    venv = root / ".venv"
    py = venv / "Scripts" / "python.exe"
    pip = [str(py), "-m", "pip", "install", "--disable-pip-version-check", "--progress-bar", "off"]
    trust = ["--use-feature=truststore"]       # the AV on some machines intercepts TLS
    steps = [
        ("建立獨立環境", [sys.executable, "-m", "venv", str(venv)]),
        ("下載 PyTorch（約 200 MB）", pip + trust + TORCH + ["--index-url", TORCH_INDEX]),
        ("下載影像 AI 套件", pip + trust + PACKAGES),
        ("檢查安裝", [str(py), "-c", "import torch, cv2, basicsr, gfpgan, realesrgan, facexlib;"
                                    "print('image-ai-ok')"]),
    ]
    for i, (label, args) in enumerate(steps, 1):
        if label == "建立獨立環境" and py.is_file():
            continue
        _write_status(state="running", step=label, step_no=i, steps=len(steps),
                      started=(install_status().get("started") or time.time()))
        proc = run_(args)
        if getattr(proc, "returncode", 1) != 0:
            tail = ((getattr(proc, "stderr", "") or "") + (getattr(proc, "stdout", "") or ""))[-400:]
            _write_status(state="failed", step=label, error=tail.strip() or "failed")
            return False
    _ready_stamp().write_text(time.strftime("%Y-%m-%d %H:%M"), encoding="utf-8")
    _write_status(state="ready", step="完成")
    return True


if __name__ == "__main__":
    if "--install" in sys.argv:
        sys.exit(0 if install() else 1)
