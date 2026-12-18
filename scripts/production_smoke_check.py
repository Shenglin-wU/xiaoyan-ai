"""Post-install smoke check for a clean Windows machine.

Run this after installing Xiaoyan AI on a test PC:
    python scripts/production_smoke_check.py

It verifies the local brain, runtime diagnostics, update metadata, and writes a
diagnostic bundle. Manual checks such as microphone permission, YouTube playback,
PDF download, and uninstall still require the tester to interact with Windows.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


BASE = "http://127.0.0.1:8800"


def _get(path: str, timeout: float = 4.0) -> tuple[bool, dict | str]:
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace")
        try:
            return True, json.loads(raw)
        except Exception:  # noqa: BLE001
            return True, raw
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def _post(path: str, timeout: float = 8.0) -> tuple[bool, dict | str]:
    try:
        req = urllib.request.Request(BASE + path, data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace")
        return True, json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def run() -> dict:
    checks = []
    ok, data = _get("/healthz", timeout=2.0)
    checks.append({"name": "healthz", "ok": ok, "detail": data})

    # Give first-launch uvicorn a moment if the shortcut just started it.
    if not ok:
        time.sleep(2)
        ok, data = _get("/healthz", timeout=2.0)
        checks.append({"name": "healthz_retry", "ok": ok, "detail": data})

    ok, data = _get("/api/runtime/status")
    checks.append({"name": "runtime_status", "ok": ok and bool(data.get("ok")) if isinstance(data, dict) else ok,
                   "detail": data})

    ok, data = _get("/api/runtime/diagnostics")
    checks.append({"name": "runtime_diagnostics",
                   "ok": ok and bool((data.get("diagnostics") or {}).get("checks")) if isinstance(data, dict) else False,
                   "detail": data})

    ok, data = _post("/api/runtime/diagnostic-bundle")
    checks.append({"name": "diagnostic_bundle",
                   "ok": ok and bool((data.get("bundle") or {}).get("path")) if isinstance(data, dict) else False,
                   "detail": data})

    ok, data = _get("/api/runtime/voice-latency")
    checks.append({
        "name": "voice_latency_metrics",
        "ok": ok and isinstance(data.get("voice_latency"), dict) if isinstance(data, dict) else False,
        "detail": data,
    })

    ok, data = _get("/api/runtime/update-preservation")
    preservation = data.get("update_preservation") if isinstance(data, dict) else None
    checks.append({
        "name": "update_preservation",
        "ok": ok and isinstance(preservation, dict) and bool(preservation.get("ok", False)),
        "detail": data,
    })

    report = {
        "ok": all(c["ok"] for c in checks),
        "checks": checks,
        "manual_required": [
            "用官網帳號登入小言球。",
            "測試麥克風：叫小言名字 + 早安。",
            "測試 YouTube：開啟 YouTube 播放熱血音樂。",
            "測試 PDF：請小言把一段文字整理成 PDF 並下載。",
            "測試解除安裝：解除安裝後確認小言球、背景服務、桌面捷徑消失。",
        ],
    }
    out = Path.cwd() / "production-smoke-report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_path"] = str(out)
    return report


if __name__ == "__main__":
    result = run()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["ok"] else 1)
