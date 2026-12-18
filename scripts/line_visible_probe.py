"""Privacy-safe readiness probe for LINE visible-window field tests.

This script does not read LINE message text, window titles, screenshots,
clipboard, files, or account data.  It only checks whether the foreground app
looks like LINE and whether a LINE window is present, then writes a small report
that helps decide if task-34/task-35 can be sampled safely.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DEFAULT_OUTPUT = ROOT / "reports" / "line-visible-probe.json"


def _is_line_window(row: dict[str, Any]) -> bool:
    process = str(row.get("process_name") or "").lower()
    title = str(row.get("title") or "").lower()
    return "line" in process or title == "line" or title.startswith("line ")


def build_report(*, service_module: Any | None = None) -> dict[str, Any]:
    if service_module is None:
        from app.desktop import service as service_module

    active_raw = service_module.execute("get_active_window", {})
    windows_raw = service_module.execute("list_windows", {"max_windows": 80})

    active_ok = bool(active_raw.get("success"))
    windows_ok = bool(windows_raw.get("success"))
    active_is_line = active_ok and _is_line_window(active_raw)
    windows = windows_raw.get("windows") if isinstance(windows_raw.get("windows"), list) else []
    line_window_count = sum(1 for row in windows if isinstance(row, dict) and _is_line_window(row))

    ready = bool(active_is_line)
    if ready:
        next_actions = [
            "LINE 目前在前景。請只使用一次性/測試聊天室，然後執行 local_operation_field_session.py 的 task-34/task-35。",
        ]
    elif line_window_count:
        next_actions = [
            "執行 task-34/task-35 前，請先把一次性/測試 LINE 聊天室切到前景。",
        ]
    else:
        next_actions = [
            "執行 task-34/task-35 前，請先開啟 LINE 並選擇一次性/測試聊天室。",
        ]

    return {
        "schema_version": 1,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "ready_for_line_visible_sampling": ready,
        "active_window_available": active_ok,
        "active_app_is_line": bool(active_is_line),
        "line_window_present": bool(line_window_count),
        "line_window_count": int(line_window_count),
        "errors": [
            value for value in [
                None if active_ok else str(active_raw.get("error_type") or "active_window_unavailable"),
                None if windows_ok else str(windows_raw.get("error_type") or "window_list_unavailable"),
            ] if value
        ],
        "next_actions": next_actions,
        "privacy": "no_titles_no_messages_no_screenshots_no_clipboard_no_accounts_no_paths",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args()

    report = build_report()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["active_window_available"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
