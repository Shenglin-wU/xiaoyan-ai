"""Measured local Whisper model selection and warmup state.

Selection is based on real faster-whisper inference in the isolated voice
runtime.  It never infers model quality from a NumPy arithmetic score.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path

_lock = threading.Lock()
_warm_state = {"model": "", "installed": False, "warmed": False,
               "reason": "not_checked", "warmup_ms": None}
_BENCHMARK_NAME = "whisper_inference_v1"


def _profile_path() -> Path:
    from app import paths

    return paths.DATA_ROOT / "voice" / "whisper_model_profile.json"


def benchmark_model(model: str, *, timeout_s: float = 600.0) -> dict:
    """Run one real inference benchmark in the isolated Whisper environment."""
    from app.voice.stt import whisper_bridge

    if not whisper_bridge.engine_available():
        return {"model": model, "ok": False, "reason": "engine_not_installed"}
    cmd = [
        str(whisper_bridge.whisper_python()),
        str(whisper_bridge.worker_script()),
        "--benchmark",
        "--model", model,
        "--hf-home", str(whisper_bridge.hf_home()),
    ]
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout_s, env=env)
    except subprocess.TimeoutExpired:
        return {"model": model, "ok": False, "reason": "benchmark_timeout"}
    except Exception as exc:  # noqa: BLE001
        return {"model": model, "ok": False,
                "reason": f"benchmark_error:{type(exc).__name__}"}
    line = next((item.strip() for item in reversed((proc.stdout or "").splitlines())
                 if item.strip()), "")
    try:
        result = json.loads(line)
    except Exception:  # noqa: BLE001
        return {"model": model, "ok": False, "reason": "bad_benchmark_output"}
    if not isinstance(result, dict):
        return {"model": model, "ok": False, "reason": "bad_benchmark_output"}
    result.setdefault("model", model)
    return result


def _usable(result: dict) -> bool:
    return bool(result.get("ok")) and float(result.get("rtf") or 99.0) <= 0.85 \
        and float(result.get("init_ms") or 999999.0) <= 60_000.0 \
        and float(result.get("peak_memory_mb") or 999999.0) <= 2_500.0


def _small_has_medium_headroom(result: dict) -> bool:
    return _usable(result) and float(result.get("rtf") or 99.0) <= 0.35 \
        and float(result.get("init_ms") or 999999.0) <= 25_000.0 \
        and float(result.get("peak_memory_mb") or 999999.0) <= 1_800.0


def run_microbenchmark() -> dict:
    """Benchmark base/small, and medium only when small has ample headroom."""
    results = [benchmark_model("base"), benchmark_model("small")]
    base, small = results
    # Ordinary laptops prefer small.  Base is selected only when small cannot
    # keep up and base has a valid measured result.
    selected = "small"
    if not _usable(small) and _usable(base):
        selected = "base"
    elif _small_has_medium_headroom(small):
        medium = benchmark_model("medium")
        results.append(medium)
        if (_usable(medium)
                and float(medium.get("peak_memory_mb") or 999999.0) <= 4_000.0):
            selected = "medium"
    return {
        "benchmark": _BENCHMARK_NAME,
        "selected_model": selected,
        "results": results,
    }


def _load_profile() -> dict:
    try:
        data = json.loads(_profile_path().read_text(encoding="utf-8"))
        return data if data.get("benchmark") == _BENCHMARK_NAME else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_profile(profile: dict) -> None:
    path = _profile_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile, ensure_ascii=True, indent=2), encoding="utf-8")


def select_whisper_model(*, force_benchmark: bool = False) -> str:
    override = os.environ.get("XIAOYAN_WHISPER_MODEL", "").strip()
    if override:
        return override
    with _lock:
        profile = {} if force_benchmark else _load_profile()
        if not profile:
            profile = run_microbenchmark()
            _save_profile(profile)
        return str(profile.get("selected_model") or "small")


def current_selected_model() -> str:
    """Read current selection without starting downloads or a benchmark."""
    override = os.environ.get("XIAOYAN_WHISPER_MODEL", "").strip()
    if override:
        return override
    return str(_load_profile().get("selected_model") or "small")


def mark_warmup(*, model: str, installed: bool, warmed: bool,
                reason: str, warmup_ms: float | None = None) -> None:
    with _lock:
        _warm_state.update({
            "model": str(model or ""), "installed": bool(installed),
            "warmed": bool(warmed), "reason": str(reason or ""),
            "warmup_ms": None if warmup_ms is None else round(float(warmup_ms), 1),
        })


def warmup_status() -> dict:
    with _lock:
        state = dict(_warm_state)
    profile = _load_profile()
    state["benchmark"] = {
        "name": profile.get("benchmark") or "not_run",
        "selected_model": profile.get("selected_model") or state.get("model"),
        "results": profile.get("results") or [],
    }
    return state
