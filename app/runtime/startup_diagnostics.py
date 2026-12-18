"""Startup diagnostics for packaged installs and field testing.

Fast, read-only checks only. This module does not read browser history, cookies,
passwords, or user file contents.
"""

from __future__ import annotations

import importlib.util
import platform
import sys
from pathlib import Path
from typing import Any

from app import paths


def _check(name: str, ok: bool, detail: str = "", fix: str = "") -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "detail": detail, "fix": fix}


def _importable(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def run() -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    try:
        paths.ensure_dirs()
        writable = paths.DATA_ROOT.exists() and paths.LOGS_PATH.exists()
        probe = paths.LOGS_PATH / ".diagnostic_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        checks.append(_check("runtime_paths", writable, str(paths.DATA_ROOT),
                             "重新安裝或確認使用者資料夾有寫入權限。"))
    except Exception as e:  # noqa: BLE001
        checks.append(_check("runtime_paths", False, f"{type(e).__name__}: {e}",
                             "重新安裝或改用一般使用者可寫入的位置。"))

    checks.append(_check("python", sys.version_info >= (3, 11),
                         platform.python_version(),
                         "請使用安裝檔內建的 Python 執行環境。"))

    for mod, fix in (
        ("edge_tts", "執行語音引擎安裝或重新安裝小言。"),
        ("sounddevice", "執行語音引擎安裝，並確認麥克風權限。"),
        ("faster_whisper", "執行語音辨識套件安裝，或使用雲端 STT。"),
    ):
        checks.append(_check(f"module:{mod}", _importable(mod),
                             "installed" if _importable(mod) else "missing", fix))

    try:
        from app.voice import runtime as voice_runtime

        vs = voice_runtime.status()
        checks.append(_check("voice_runtime", True, vs.get("label", ""),
                             "到小言設定開啟語音，並確認麥克風授權。"))
    except Exception as e:  # noqa: BLE001
        checks.append(_check("voice_runtime", False, f"{type(e).__name__}: {e}",
                             "重新啟動小言或重裝語音元件。"))

    try:
        from app.voice import tts_provider_registry
        from app.orb import voice_out

        st = tts_provider_registry.status()
        checks.append(_check("tts_output", voice_out.is_enabled(),
                             f"enabled={voice_out.is_enabled()} providers={st.get('providers', [])}",
                             "在對話球開啟語音回覆，或安裝神經語音套件。"))
    except Exception as e:  # noqa: BLE001
        checks.append(_check("tts_output", False, f"{type(e).__name__}: {e}",
                             "重新安裝語音套件。"))

    try:
        from app.runtime import heartbeat, keepalive

        agg = heartbeat.aggregate()
        checks.append(_check("heartbeat", bool(agg.get("ok")), str(agg.get("subsystems", [])),
                             "重啟小言背景服務。"))
        checks.append(_check("keepalive", True, str(keepalive.status()),
                             "若隔夜延遲，查看 keepalive 狀態與 runtime 日誌。"))
    except Exception as e:  # noqa: BLE001
        checks.append(_check("runtime_health", False, f"{type(e).__name__}: {e}",
                             "重啟小言背景服務。"))

    try:
        from app.browser import runtime_router

        checks.append(_check("browser_runtime", True, runtime_router.runtime_mode(),
                             "確認 Chrome/Edge 已安裝，或重新啟動瀏覽器。"))
    except Exception as e:  # noqa: BLE001
        checks.append(_check("browser_runtime", False, f"{type(e).__name__}: {e}",
                             "重新安裝或修復瀏覽器控制元件。"))

    ok = all(c["ok"] for c in checks if c["name"] not in {"module:faster_whisper"})
    issues = [c for c in checks if not c["ok"]]
    return {
        "ok": ok,
        "summary": "診斷通過。" if ok else f"發現 {len(issues)} 個需要注意的項目。",
        "checks": checks,
        "issues": issues,
    }
