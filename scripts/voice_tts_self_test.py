"""Run a local desktop TTS queue self-test and save a privacy-safe report.

This is diagnostic evidence only. It verifies that the local speaker/TTS queue
can start, but it must never be counted as formal ``physical_mic`` evidence.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = "http://127.0.0.1:8800"


def _post_json(url: str, payload: dict[str, Any], *, timeout: float) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "XiaoyanTtsSelfTest/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        raw = res.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = {"ok": False, "reason": "invalid_json_response"}
        return int(getattr(res, "status", 0) or 0), body if isinstance(body, dict) else {}


def run(*, base_url: str = DEFAULT_URL, timeout: float = 12.0) -> dict[str, Any]:
    endpoint = base_url.rstrip("/") + "/api/voice/tts-self-test"
    started = time.perf_counter()
    try:
        status, body = _post_json(endpoint, {"text": "Xiaoyan voice diagnostic."}, timeout=timeout)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        ok = bool(body.get("ok"))
        return {
            "schema_version": 1,
            "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
            "ok": ok,
            "status": status,
            "reason": str(body.get("reason") or ("ok" if ok else "unknown"))[:80],
            "latency_ms": body.get("latency_ms") if ok else elapsed_ms,
            "capture_mode": str(body.get("capture_mode") or "desktop_tts_self_test")[:40],
            "formal_evidence": bool(body.get("formal_evidence")),
            "checks": {
                "local_api_reachable": 200 <= status < 500,
                "tts_started": ok,
                "diagnostic_only": body.get("formal_evidence") is False,
            },
            "next_actions": _next_actions(ok=ok, reason=str(body.get("reason") or "")),
            "privacy": "status_reason_latency_only_no_text_no_audio_no_account_no_path",
        }
    except urllib.error.HTTPError as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        return _error_report(f"http_error_{int(exc.code or 0)}", elapsed_ms,
                             status=int(exc.code or 0))
    except urllib.error.URLError as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        return _error_report(f"url_error:{type(exc.reason).__name__}", elapsed_ms)
    except TimeoutError:
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        return _error_report("timeout", elapsed_ms)
    except Exception as exc:  # noqa: BLE001
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        return _error_report(f"{type(exc).__name__}", elapsed_ms)


def _error_report(reason: str, elapsed_ms: float, *, status: int = 0) -> dict[str, Any]:
    local_api_reachable = 200 <= int(status or 0) < 500
    return {
        "schema_version": 1,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "ok": False,
        "status": status,
        "reason": reason[:80],
        "latency_ms": elapsed_ms,
        "capture_mode": "desktop_tts_self_test",
        "formal_evidence": False,
        "checks": {
            "local_api_reachable": local_api_reachable,
            "tts_started": False,
            "diagnostic_only": True,
        },
        "next_actions": _next_actions(ok=False, reason=reason),
        "privacy": "status_reason_latency_only_no_text_no_audio_no_account_no_path",
    }


def _next_actions(*, ok: bool, reason: str) -> list[str]:
    if ok:
        return [
            "Desktop TTS self-test started; now collect formal physical_mic samples through the desktop orb.",
        ]
    reason = (reason or "").lower()
    if "voice_output_disabled" in reason:
        return ["Enable spoken replies in the desktop orb, then rerun this self-test."]
    if "tts_not_queued" in reason:
        return ["Check the desktop TTS output gate and recent orb logs, then rerun this self-test."]
    if "timeout" in reason:
        return ["Check audio playback, PowerShell MediaPlayer, and TTS provider startup time."]
    if "http_error_404" in reason:
        return ["Restart the Xiaoyan local service so it runs the build that includes /api/voice/tts-self-test."]
    if "http_error" in reason:
        return ["Check the Xiaoyan local service logs, then rerun this self-test."]
    if "url_error" in reason:
        return ["Start the Xiaoyan local service, then rerun this self-test."]
    return ["Run /api/voice/diagnostics and export the runtime diagnostic bundle."]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=DEFAULT_URL)
    parser.add_argument("--timeout", type=float, default=12.0)
    parser.add_argument("--output", default="reports/voice-tts-self-test.json")
    parser.add_argument("--enforce", action="store_true")
    args = parser.parse_args()

    result = run(base_url=args.base_url, timeout=args.timeout)
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if args.enforce and result.get("ok") is not True else 0


if __name__ == "__main__":
    raise SystemExit(main())
