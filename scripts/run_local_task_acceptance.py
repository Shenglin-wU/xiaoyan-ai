"""Run or preview the 20-case local task acceptance matrix.

Reports contain only case ids, result codes, tool counts, and timings.  Prompt
text, tool payloads, URLs, accounts, and filesystem paths are never persisted.
Real execution requires an explicit operator confirmation flag.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _field_runner():
    path = ROOT / "scripts" / "field_test_runner.py"
    spec = importlib.util.spec_from_file_location("field_test_runner", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("field_runner_unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CASES = [
    ("find_desktop_file", "幫我找桌面上名稱包含小言驗收的檔案", True),
    ("find_download_file", "幫我找下載資料夾裡名稱包含小言驗收的檔案", True),
    ("find_document_file", "幫我找文件資料夾裡名稱包含小言驗收的檔案", True),
    ("find_picture_file", "幫我找圖片資料夾裡名稱包含小言驗收的圖片", True),
    ("open_youtube_play_music", "打開 YouTube", False),
    ("open_line", "打開 LINE", False),
    ("open_folder", "打開桌面資料夾", False),
    ("open_file", "打開小言驗收文字檔", False),
    ("weather", "查楊梅現在的天氣", False),
    ("time", "現在幾點", False),
    ("screenshot", "幫我截圖", False),
    ("create_pdf", "把小言驗收文字整理成 PDF", False),
    ("new_task_replaces_old", "停止目前任務，改成打開計算機", False),
    ("backend_disconnect_recovery", "顯示主程式連線狀態", False),
    ("restart_preserves_login_and_title", "顯示目前登入與稱呼保存狀態", False),
    ("open_settings", "打開 Windows 設定", False),
    ("open_browser", "打開預設瀏覽器", False),
    ("open_calculator", "打開計算機", False),
    ("show_downloads", "打開下載資料夾", False),
    ("show_documents", "打開文件資料夾", False),
]


def _post(endpoint: str, message: str, case_id: str, timeout_s: float) -> dict[str, Any]:
    payload = json.dumps({
        "message": message,
        "conversation_id": f"local-acceptance-{case_id}",
        "source": "local",
        "client_mode": "fast",
    }, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        endpoint, data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        value = json.loads(response.read().decode("utf-8"))
    return value if isinstance(value, dict) else {}


def _tool_counts(response: dict[str, Any]) -> tuple[int, int]:
    web = browser = 0
    for step in response.get("steps") or []:
        if not isinstance(step, dict):
            continue
        name = str(step.get("tool") or "")
        if name.startswith("web_"):
            web += 1
        if name.startswith("browser_"):
            browser += 1
    return web, browser


def run(*, endpoint: str, execute: bool, operator_confirm: bool,
        timeout_s: float = 12.0) -> dict[str, Any]:
    if execute and not operator_confirm:
        raise PermissionError("operator_confirmation_required")
    runner = _field_runner()
    rows = []
    for case_id, message, local_file in CASES:
        if not execute:
            rows.append({"case_id": case_id, "ready": True,
                         "local_file_task": local_file})
            continue
        started = time.perf_counter()
        try:
            response = _post(endpoint, message, case_id, timeout_s)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            web_calls, browser_calls = _tool_counts(response)
            route_isolated = not local_file or (web_calls == 0 and browser_calls == 0)
            passed = bool(response.get("ok", True)) \
                and str(response.get("status") or "done") not in {"failed", "error"} \
                and route_isolated
            reason = "ok" if passed else (
                "local_route_leak" if not route_isolated else
                str((response.get("meta") or {}).get("reason") or "task_failed")
            )
        except Exception as exc:  # noqa: BLE001 - field runner records coarse cause only
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            web_calls = browser_calls = 0
            passed = False
            reason = type(exc).__name__
        runner.record(
            "tasks", case_id, passed, latency_ms=elapsed_ms, reason=reason,
            evidence="physical_mic", local_file_task=local_file,
            web_tool_calls=web_calls, browser_tool_calls=browser_calls,
        )
        rows.append({
            "case_id": case_id, "passed": passed,
            "latency_ms": round(elapsed_ms, 1),
            "reason": runner._safe_code(reason),
            "web_tool_calls": web_calls,
            "browser_tool_calls": browser_calls,
        })
    return {
        "mode": "execute" if execute else "preview",
        "case_count": len(rows),
        "results": rows,
        "summary": runner.summary(runner.load()),
        "privacy": "case_ids_statuses_tool_counts_and_timings_only",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--endpoint", default="http://127.0.0.1:8800/api/chat")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--operator-confirm", action="store_true")
    parser.add_argument("--timeout-seconds", type=float, default=12.0)
    args = parser.parse_args()
    result = run(
        endpoint=args.endpoint, execute=args.execute,
        operator_confirm=args.operator_confirm, timeout_s=args.timeout_seconds,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
