"""Running a voice worker (a separate Python that holds a heavy engine) - the one copy.

The speech-recognition, wake-word and speech-synthesis bridges each carried the same
runner word for word, and two of them the same reader of its answer (survey, 2026-11-11).
"""
from __future__ import annotations

import json
import os
import subprocess


def run(cmd: list[str], timeout: float) -> str:
    """The worker's stdout. Its stdio is forced to UTF-8 so Chinese survives on Windows
    (the console code page is cp950 and would corrupt it or raise on decode)."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=env)
    if proc.returncode != 0 and not (proc.stdout or "").strip():
        # No JSON on stdout AND a failure code: what it wrote to stderr is the reason.
        raise RuntimeError((proc.stderr or "worker_failed").strip()[:200])
    return proc.stdout or ""


def last_json(out: str) -> dict:
    """The worker prints one JSON line last (warnings may come before it)."""
    line = ""
    for ln in (out or "").splitlines():
        if ln.strip():
            line = ln.strip()
    if not line:
        return {"ok": False, "error": "empty_worker_output"}
    try:
        data = json.loads(line)
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": "bad_worker_output", "raw": line[:200]}
    return data if isinstance(data, dict) else {"ok": False, "error": "bad_worker_output"}
