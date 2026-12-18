"""Readiness check for focused local/LINE field evidence.

This consumes the summary-only output from ``local_operation_field_session.py``.
It does not inspect LINE content, prompt text, file paths, accounts, URLs, or
tool payloads. The goal is to distinguish real product HTTP evidence from a
dry-run preview before the formal release dashboard claims local operation
coverage.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = ROOT / "reports" / "local-operation-field-session-run.json"
DEFAULT_OUTPUT = ROOT / "reports" / "local-operation-field-readiness.json"
REQUIRED_SAFE_TASK_IDS = ("task-31", "task-32", "task-33", "task-34", "task-35")
OPTIONAL_SEND_TASK_IDS = ("task-36",)
COMPLETED_STATUSES = {"done", "completed", "success", "ok", "已完成"}


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _result_by_id(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in report.get("results") or []:
        if isinstance(row, dict) and row.get("id"):
            out[str(row["id"])] = row
    return out


def _task_check(task_id: str, rows: dict[str, dict[str, Any]]) -> dict[str, Any]:
    row = rows.get(task_id) or {}
    sent = row.get("sent") is True
    ok = row.get("ok") is True
    status = str(row.get("status") or "")
    verified_steps = int(row.get("verified_steps") or 0)
    reason = str(row.get("reason") or "")
    completed = status in COMPLETED_STATUSES
    if task_id == "task-35" and reason == "direct_line_reply_drafted":
        # A LINE reply draft intentionally pauses for user confirmation before
        # send. That "needs attention" state is the expected safe completion
        # for the draft-only field check.
        completed = True
    return {
        "id": task_id,
        "present": bool(row),
        "sent": sent,
        "ok": ok,
        "status": row.get("status"),
        "reason": row.get("reason"),
        "route": row.get("route"),
        "intent": row.get("intent"),
        "elapsed_ms": row.get("elapsed_ms"),
        "verified_steps": verified_steps,
        "completed": completed,
        "passed": sent and ok and completed and verified_steps > 0,
    }


def readiness(report: dict[str, Any] | None = None) -> dict[str, Any]:
    report = report if isinstance(report, dict) else _read_json(DEFAULT_INPUT)
    rows = _result_by_id(report)
    safe_checks = [_task_check(task_id, rows) for task_id in REQUIRED_SAFE_TASK_IDS]
    send_checks = [_task_check(task_id, rows) for task_id in OPTIONAL_SEND_TASK_IDS]
    product_http = report.get("mode") == "product_http"
    sent_count = int(report.get("sent_count") or 0)
    safe_passed = product_http and sent_count > 0 and all(row["passed"] for row in safe_checks)
    send_tested = any(row["passed"] for row in send_checks)
    blockers: list[str] = []
    warnings: list[str] = []
    if not report:
        blockers.append("local_operation_field_session_missing")
    elif not product_http:
        blockers.append("local_operation_field_session_not_product_http")
    elif sent_count <= 0:
        blockers.append("local_operation_field_session_sent_zero_tasks")
    for row in safe_checks:
        if not row["passed"]:
            blockers.append(f"required_local_task_not_passed:{row['id']}")
    if not send_tested:
        warnings.append("line_send_not_tested_optional_high_risk")
    failure_reasons = [
        str(row.get("reason") or "")
        for row in [*safe_checks, *send_checks]
        if not row.get("passed")
    ]
    return {
        "schema_version": 1,
        "passed": safe_passed,
        "product_http": product_http,
        "client_mode": report.get("client_mode"),
        "selected_count": report.get("selected_count"),
        "sent_count": sent_count,
        "include_send": report.get("include_send"),
        "safe_task_checks": safe_checks,
        "send_task_checks": send_checks,
        "send_tested": send_tested,
        "blockers": blockers,
        "warnings": warnings,
        "next_actions": _next_actions(blockers, warnings, failure_reasons),
        "privacy": "task_ids_intents_routes_statuses_timings_only_no_prompts_no_line_content_no_paths_no_accounts",
    }


def _next_actions(blockers: list[str], warnings: list[str],
                  failure_reasons: list[str] | None = None) -> list[str]:
    actions: list[str] = []
    failure_reasons = failure_reasons or []
    if "local_operation_field_session_missing" in blockers:
        actions.append("執行：python scripts/local_operation_field_session.py --operator-confirm")
    elif "local_operation_field_session_not_product_http" in blockers:
        actions.append("請在小言執行中重新跑 local_operation_field_session.py --operator-confirm。")
    elif any("web_preflight_open_failed" in reason for reason in failure_reasons):
        actions.append(
            "請重啟小言 runtime，載入本機桌面路由保護後，再重跑 "
            "local_operation_field_session.py --operator-confirm。"
        )
    elif any(blocker.endswith(":task-34") or blocker.endswith(":task-35")
             for blocker in blockers):
        actions.append(
            "請準備一次性 LINE 測試聊天室，確認畫面只包含測試內容，然後執行："
            "python scripts/local_operation_field_session.py --operator-confirm "
            "--i-understand-line-visible --task-id task-34 --task-id task-35"
        )
    elif blockers:
        actions.append("請檢查本機操作實機 session 失敗原因，並匯出 runtime 診斷包。")
    if "line_send_not_tested_optional_high_risk" in warnings:
        actions.append(
            "選用：只在一次性 LINE 測試聊天室中測試送出，指令加上 "
            "--include-send --i-understand-line-send。"
        )
    if not actions:
        actions.append("本機/LINE 安全實機證據已完成；請刷新 release_dashboard.py。")
    return actions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default=str(DEFAULT_INPUT))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args(argv)
    input_path = Path(args.input)
    output_path = Path(args.output)
    if not input_path.is_absolute():
        input_path = ROOT / input_path
    if not output_path.is_absolute():
        output_path = ROOT / output_path
    result = readiness(_read_json(input_path))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
