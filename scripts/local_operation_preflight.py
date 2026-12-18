"""Contract preflight for fast local computer-operation routes.

This is a privacy-safe self-check. It verifies that common local commands route
through deterministic handlers instead of the LLM/tool loop, and that LINE
replying drafts first and sends only after an explicit confirmation. It does not
open real apps, read real LINE content, or create formal physical field evidence.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("XIAOYAN_JSON_STDOUT", "1")
sys.path.insert(0, str(ROOT))

from app.agent import direct_local_tasks, progress  # noqa: E402
from app.files import browse  # noqa: E402
from app.tools.results import ToolResult  # noqa: E402


def _ok(summary: str = "ok", data: dict[str, Any] | None = None) -> ToolResult:
    return ToolResult(success=True, summary=summary, data=data or {}, executed=True, verified=True)


def _redact_args(args: dict[str, Any]) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    for key, value in args.items():
        if key in {"path", "text"}:
            safe[key] = "<redacted>"
        elif key in {"target_ref"}:
            safe[key] = "<ref>"
        else:
            safe[key] = value
    return safe


class _FakeDesktop:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def dispatch(self, name: str, args: dict[str, Any]) -> ToolResult:
        args = args or {}
        self.calls.append({"tool": name, "args": _redact_args(args)})
        if name == "desktop_snapshot":
            return _ok("snapshot", {
                "window": {"title": "LINE", "process_name": "LINE.exe"},
                "revision": 7,
                "element_count": 4,
                "elements": [
                    {"name": "搜尋", "ref": "ui-1"},
                    {"name": "小明", "ref": "chat-1"},
                    {"name": "明天十點見", "ref": "msg-1"},
                    {"name": "訊息輸入", "ref": "ui-2"},
                ],
            })
        if name == "desktop_get_active_window":
            return _ok("active", {"title": "LINE", "process_name": "LINE.exe"})
        return _ok(name)


@contextmanager
def _patched_environment(fake: _FakeDesktop, home: Path):
    original_dispatch = direct_local_tasks.registry.dispatch
    original_direct_home = direct_local_tasks.Path.home
    original_browse_home = browse.Path.home
    direct_local_tasks.registry.dispatch = fake.dispatch
    direct_local_tasks.Path.home = staticmethod(lambda: home)
    browse.Path.home = staticmethod(lambda: home)
    direct_local_tasks._LINE_PENDING.clear()
    try:
        yield
    finally:
        direct_local_tasks.registry.dispatch = original_dispatch
        direct_local_tasks.Path.home = original_direct_home
        browse.Path.home = original_browse_home
        direct_local_tasks._LINE_PENDING.clear()


def _run_case(case: dict[str, Any], fake: _FakeDesktop) -> dict[str, Any]:
    before = len(fake.calls)
    started = time.perf_counter()
    envelope = direct_local_tasks.maybe_handle(case["prompt"], case.get("conversation_id", "preflight"))
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    calls = fake.calls[before:]
    reason = ((envelope or {}).get("meta") or {}).get("reason")
    status = (envelope or {}).get("status")
    expected_reason = case["expected_reason"]
    expected_status = case.get("expected_status")
    forbidden = set(case.get("forbidden_tools") or [])
    passed = (
        envelope is not None
        and reason == expected_reason
        and (expected_status is None or status == expected_status)
        and not any(row["tool"] in forbidden for row in calls)
    )
    return {
        "id": case["id"],
        "passed": passed,
        "reason": reason,
        "expected_reason": expected_reason,
        "status": status,
        "expected_status": expected_status,
        "tool_calls": calls,
        "latency_ms": elapsed_ms,
        "safety": case.get("safety", "low_risk_or_mocked"),
    }


def build_report() -> dict[str, Any]:
    tmp_parent = ROOT / "runtime" / "_local_operation_preflight"
    tmp_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="session-", dir=tmp_parent) as tmp:
        home = Path(tmp)
        desktop = home / "Desktop"
        downloads = home / "Downloads"
        desktop.mkdir(parents=True, exist_ok=True)
        downloads.mkdir(parents=True, exist_ok=True)
        target = desktop / "測試報表.txt"
        target.write_text("preflight", encoding="utf-8")
        explicit = downloads / "指定檔案.txt"
        explicit.write_text("preflight", encoding="utf-8")

        cases = [
            {
                "id": "open_file_manager",
                "prompt": "打開電腦裡的資料夾",
                "expected_reason": "direct_open_file_manager",
            },
            {
                "id": "open_common_folder",
                "prompt": "打開下載資料夾",
                "expected_reason": "direct_open_common_folder",
            },
            {
                "id": "open_explicit_path",
                "prompt": f"打開 {explicit}",
                "expected_reason": "direct_open_path",
            },
            {
                "id": "open_named_local_item",
                "prompt": "打開桌面資料夾裡的測試報表",
                "expected_reason": "direct_open_named_local_item",
            },
            {
                "id": "open_line_app",
                "prompt": "打開 LINE 軟體",
                "expected_reason": "direct_open_app",
            },
            {
                "id": "read_line_visible_messages",
                "prompt": "讀 LINE 訊息",
                "expected_reason": "direct_line_read",
            },
            {
                "id": "draft_line_reply",
                "prompt": "在目前 LINE 聊天室回覆：收到，我稍後處理",
                "conversation_id": "line-draft",
                "expected_reason": "direct_line_reply_drafted",
                "expected_status": progress.NEEDS_USER_ATTENTION,
                "forbidden_tools": ["desktop_press_key"],
                "safety": "draft_only_no_send_until_confirmed",
            },
            {
                "id": "send_line_reply_after_confirmation",
                "prompt": "確定送出",
                "conversation_id": "line-draft",
                # A key press proves the key went out, not that LINE delivered the
                # message. With only key_sent as evidence the honest answer is
                # "Enter pressed, delivery not seen", reported as PARTIAL.
                "expected_reason": "direct_line_reply_enter_unverified",
                "expected_status": progress.PARTIAL,
                "safety": "requires_existing_pending_draft_and_line_foreground",
            },
        ]
        fake = _FakeDesktop()
        with _patched_environment(fake, home):
            # Seed the pending draft scenario immediately before confirmation.
            results = []
            for case in cases:
                results.append(_run_case(case, fake))

    missing = [row["id"] for row in results if not row["passed"]]
    return {
        "schema_version": 1,
        "passed": not missing,
        "case_count": len(results),
        "passed_count": len(results) - len(missing),
        "failed_cases": missing,
        "cases": results,
        "coverage": {
            "open_folder": any(r["id"] == "open_common_folder" and r["passed"] for r in results),
            "open_file_manager": any(r["id"] == "open_file_manager" and r["passed"] for r in results),
            "open_path": any(r["id"] == "open_explicit_path" and r["passed"] for r in results),
            "open_local_item": any(r["id"] == "open_named_local_item" and r["passed"] for r in results),
            "open_line": any(r["id"] == "open_line_app" and r["passed"] for r in results),
            "line_read": any(r["id"] == "read_line_visible_messages" and r["passed"] for r in results),
            "line_reply_draft": any(r["id"] == "draft_line_reply" and r["passed"] for r in results),
            "line_reply_send_confirmed": any(
                r["id"] == "send_line_reply_after_confirmation" and r["passed"]
                for r in results
            ),
        },
        "next_actions": (
            ["本機操作路由合約已通過；請透過桌面對話球收集真實實機速度樣本。"]
            if not missing else
            ["請先修復失敗的本機操作路由合約，再收集實機樣本。"]
        ),
        "evidence_kind": "contract_preflight_not_physical_field_evidence",
        "privacy": "route_reasons_tool_names_and_redacted_args_only_no_line_content_no_paths_no_accounts",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="reports/local-operation-preflight.json")
    args = parser.parse_args(argv)
    report = build_report()
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
