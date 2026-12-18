"""Collect real product evidence for local computer-operation tasks.

This is the focused companion to ``field_quality_session.py``.  It sends only
the local-operation prompts through the real ``/api/chat`` surface so the
runtime can record privacy-safe field telemetry for opening folders/files/apps
and LINE visible-window workflows.

The report written by this script intentionally excludes prompt text, LINE
content, accounts, URLs, file paths, and tool payloads.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SESSION = ROOT / "reports" / "field-quality-session.json"
DEFAULT_OUTPUT = ROOT / "reports" / "local-operation-field-session-run.json"
DEFAULT_ENDPOINT = "http://127.0.0.1:8800/api/chat"
SAFE_TASK_IDS = ("task-31", "task-32", "task-33", "task-34", "task-35")
OPTIONAL_LOCAL_TASK_IDS = ("task-37", "task-38")
SEND_TASK_IDS = ("task-36",)
LOCAL_FIXTURE_TASK_IDS = {"task-33", "task-38"}
LINE_VISIBLE_TASK_IDS = {"task-34", "task-35"}


def _load_field_quality_module():
    path = ROOT / "scripts" / "field_quality_session.py"
    spec = importlib.util.spec_from_file_location("field_quality_session", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot_load_field_quality_session")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_or_build_session(path: Path) -> dict[str, Any]:
    if path.exists():
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict):
            return value
    module = _load_field_quality_module()
    return module.build_session(task_count=40, voice_count=0)


def _read_report(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _task_catalog() -> list[dict[str, str]]:
    module = _load_field_quality_module()
    prompts = getattr(module, "TASK_PROMPTS", [])
    return [item for item in prompts if isinstance(item, dict)]


def _merge_rows(existing: list[dict[str, Any]], current: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for row in [*existing, *current]:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        task_id = str(row["id"])
        if task_id not in order:
            order.append(task_id)
        merged[task_id] = row
    return [merged[task_id] for task_id in order]


def select_tasks(session: dict[str, Any], *, include_send: bool = False,
                 max_tasks: int = 0,
                 task_ids: list[str] | tuple[str, ...] | None = None) -> list[dict[str, str]]:
    allowed = set(SAFE_TASK_IDS) | set(OPTIONAL_LOCAL_TASK_IDS)
    if include_send:
        allowed.update(SEND_TASK_IDS)
    requested = {str(task_id) for task_id in (task_ids or []) if str(task_id)}
    if requested:
        allowed &= requested
    prompts = [
        item for item in (session.get("next_task_prompts") or [])
        if isinstance(item, dict)
    ]
    if requested:
        available_ids = {str(item.get("id") or "") for item in prompts}
        missing_requested = allowed - available_ids
        if missing_requested:
            prompts.extend(
                item for item in _task_catalog()
                if str(item.get("id") or "") in missing_requested
            )
    selected: list[dict[str, str]] = []
    for item in prompts:
        if not isinstance(item, dict):
            continue
        task_id = str(item.get("id") or "")
        if task_id not in allowed:
            continue
        prompt = str(item.get("prompt") or "").strip()
        if not prompt:
            continue
        selected.append({
            "id": task_id,
            "intent": str(item.get("intent") or "unknown"),
            "route": str(item.get("route") or "unknown"),
            "prompt": prompt,
            "risk": "external_send" if task_id in SEND_TASK_IDS else "safe_or_draft",
        })
        if max_tasks > 0 and len(selected) >= max_tasks:
            break
    return selected


def _ensure_local_fixtures(tasks: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Create harmless local files needed by deterministic field checks.

    This keeps the field session from searching private user files and makes
    "open a file in Downloads" test a real known file rather than whatever the
    user's machine happens to contain.
    """
    task_ids = {task.get("id") for task in tasks}
    created: list[dict[str, Any]] = []
    if "task-33" in task_ids:
        downloads = Path.home() / "Downloads"
        try:
            downloads.mkdir(parents=True, exist_ok=True)
            target = downloads / "小言測試報告.txt"
            if not target.exists():
                target.write_text(
                    "小言 AI 本機開檔測試報告。\n"
                    "這個檔案只用來驗證小言能快速開啟下載資料夾內的文件。\n",
                    encoding="utf-8",
                )
            created.append({
                "task_id": "task-33",
                "name": target.name,
                "created_or_exists": True,
            })
        except OSError as exc:
            created.append({
                "task_id": "task-33",
                "name": "小言測試報告.txt",
                "created_or_exists": False,
                "reason": type(exc).__name__,
            })
    if "task-38" in task_ids:
        sandbox = Path.home() / "Downloads" / "小言測試資料夾"
        try:
            sandbox.mkdir(parents=True, exist_ok=True)
            created.append({
                "task_id": "task-38",
                "name": sandbox.name,
                "created_or_exists": True,
            })
            for task in tasks:
                if task.get("id") == "task-38":
                    task["prompt"] = f"打開路徑 {sandbox}"
        except OSError as exc:
            created.append({
                "task_id": "task-38",
                "name": "小言測試資料夾",
                "created_or_exists": False,
                "reason": type(exc).__name__,
            })
    return created


def build_payload(task: dict[str, str], *, conversation_id: str,
                  client_mode: str = "fast", source: str = "local") -> dict[str, Any]:
    return {
        "message": task["prompt"],
        "conversation_id": conversation_id,
        "client_mode": client_mode,
        "source": source,
    }


def _post_json(endpoint: str, payload: dict[str, Any], *, timeout: float) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - operator-local endpoint
        body = resp.read().decode("utf-8", errors="replace")
    value = json.loads(body)
    if not isinstance(value, dict):
        raise ValueError("chat endpoint did not return a JSON object")
    return value


def _summarize_response(response: dict[str, Any]) -> dict[str, Any]:
    steps = response.get("steps") or []
    if not isinstance(steps, list):
        steps = []
    tool_steps = [step for step in steps if isinstance(step, dict) and step.get("tool")]
    executed = [step for step in tool_steps if step.get("success")]
    verified = [step for step in executed if step.get("verified")]
    meta = response.get("meta") if isinstance(response.get("meta"), dict) else {}
    return {
        "ok": bool(response.get("ok", True)),
        "status": str(response.get("status") or "unknown")[:40],
        "reason": str(meta.get("reason") or response.get("error_type") or "none")[:80],
        "tool_loop": meta.get("tool_loop"),
        "route_latency_ms": meta.get("route_latency_ms"),
        "tool_steps": len(tool_steps),
        "executed_steps": len(executed),
        "verified_steps": len(verified),
        "needs_user_attention": str(response.get("status") or "") in {
            "needs_user_attention", "需要使用者處理", "等待確認",
        },
    }


def run_session(*, session_path: Path = DEFAULT_SESSION, endpoint: str = DEFAULT_ENDPOINT,
                output: Path = DEFAULT_OUTPUT, conversation_id: str = "",
                client_mode: str = "fast", max_tasks: int = 0,
                task_ids: list[str] | tuple[str, ...] | None = None,
                include_send: bool = False, understand_line_send: bool = False,
                understand_line_visible: bool = False,
                timeout: float = 30.0, dry_run: bool = True,
                merge_existing: bool = True,
                operator_confirm: bool = False,
                post_json: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None) -> dict[str, Any]:
    if not dry_run and not operator_confirm:
        raise PermissionError("real local-operation sessions require --operator-confirm")
    if not dry_run and include_send and not understand_line_send:
        raise PermissionError("LINE send sampling requires --i-understand-line-send")

    session = _read_or_build_session(session_path)
    selected = select_tasks(
        session,
        include_send=include_send,
        max_tasks=max_tasks,
        task_ids=task_ids,
    )
    if not dry_run and any(task["id"] in LINE_VISIBLE_TASK_IDS for task in selected):
        if not understand_line_visible:
            raise PermissionError(
                "LINE visible read/draft sampling requires --i-understand-line-visible"
            )
    fixtures = [] if dry_run else _ensure_local_fixtures(selected)
    conversation = conversation_id or f"local-ops-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}"
    post = post_json or (lambda ep, payload: _post_json(ep, payload, timeout=timeout))

    rows: list[dict[str, Any]] = []
    for task in selected:
        row: dict[str, Any] = {
            "id": task["id"],
            "intent": task["intent"],
            "route": task["route"],
            "risk": task["risk"],
            "sent": False,
        }
        if dry_run:
            rows.append(row)
            continue
        payload = build_payload(task, conversation_id=conversation, client_mode=client_mode)
        started = time.perf_counter()
        try:
            response = post(endpoint, payload)
            row.update(_summarize_response(response))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
            row.update({"ok": False, "status": "request_failed",
                        "reason": type(exc).__name__[:80]})
        row["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        row["sent"] = True
        rows.append(row)

    existing_report = _read_report(output) if merge_existing and not dry_run else {}
    existing_rows = existing_report.get("results") if isinstance(existing_report.get("results"), list) else []
    merged_rows = _merge_rows(existing_rows, rows) if existing_rows else rows

    report = {
        "schema_version": 1,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "mode": "dry_run" if dry_run else "product_http",
        "endpoint": endpoint,
        "conversation_id": conversation,
        "client_mode": client_mode,
        "include_send": include_send,
        "requested_task_ids": list(task_ids or []),
        "selected_count": len(selected),
        "local_fixtures": fixtures,
        "sent_count": sum(1 for row in merged_rows if row.get("sent")),
        "safe_task_ids": list(SAFE_TASK_IDS),
        "optional_local_task_ids": list(OPTIONAL_LOCAL_TASK_IDS),
        "send_task_ids": list(SEND_TASK_IDS),
        "results": merged_rows,
        "next_actions": _next_actions(merged_rows, dry_run=dry_run, include_send=include_send),
        "privacy": "task_ids_intents_routes_statuses_timings_only_no_prompts_no_line_content_no_paths_no_accounts",
        "honesty": "只有透過真實產品 UI 並加上 operator confirmation 執行時，才算正式實機證據。",
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _next_actions(rows: list[dict[str, Any]], *, dry_run: bool, include_send: bool) -> list[str]:
    if dry_run:
        return [
            "請在小言執行中加上 --operator-confirm 重跑，用產品 /api/chat 收集實機證據。",
            "除非前景 LINE 聊天室是一次性測試聊天室，否則不要開啟 --include-send。",
        ]
    failed = [row for row in rows if row.get("ok") is False]
    missing_send = not include_send
    actions: list[str] = []
    if failed:
        actions.append("請檢查失敗的本機操作 rows，並匯出 runtime 診斷包。")
    if missing_send:
        actions.append("LINE 送出尚未測試；只能在一次性測試聊天室中加上 --include-send --i-understand-line-send 測試。")
    if not actions:
        actions.append("刷新 operation-speed report 與 release dashboard。")
    return actions


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", default=str(DEFAULT_SESSION))
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--conversation-id", default="")
    parser.add_argument("--client-mode", default="fast", choices=["web", "fast", "remote_relay"])
    parser.add_argument("--max-tasks", type=int, default=0)
    parser.add_argument("--task-id", action="append", default=[],
                        help="Only run a specific safe task id. Repeat to run multiple ids.")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--include-send", action="store_true")
    parser.add_argument("--i-understand-line-send", action="store_true")
    parser.add_argument("--i-understand-line-visible", action="store_true",
                        help="Allow LINE visible read/draft sampling in a disposable/test chat.")
    parser.add_argument("--operator-confirm", action="store_true")
    parser.add_argument("--no-merge-existing", action="store_true",
                        help="Do not merge product results already present in the output report.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Preview selected local-operation task ids without sending HTTP requests.")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.operator_confirm
    report = run_session(
        session_path=Path(args.session),
        endpoint=args.endpoint,
        output=Path(args.output),
        conversation_id=args.conversation_id,
        client_mode=args.client_mode,
        max_tasks=max(0, args.max_tasks),
        task_ids=list(args.task_id or []),
        include_send=args.include_send,
        understand_line_send=args.i_understand_line_send,
        understand_line_visible=args.i_understand_line_visible,
        timeout=max(1.0, args.timeout),
        dry_run=dry_run,
        merge_existing=not args.no_merge_existing,
        operator_confirm=args.operator_confirm,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if dry_run:
        print("目前只是 dry-run。請加上 --operator-confirm 才會送到產品 /api/chat endpoint。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
