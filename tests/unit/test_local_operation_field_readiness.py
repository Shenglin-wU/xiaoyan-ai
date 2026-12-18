from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "scripts" / "local_operation_field_readiness.py"
SPEC = importlib.util.spec_from_file_location("local_operation_field_readiness", PATH)
readiness_mod = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(readiness_mod)


def _row(task_id: str, *, ok: bool = True) -> dict:
    return {
        "id": task_id,
        "intent": "line_read" if task_id == "task-34" else "open_app",
        "route": "desktop",
        "sent": True,
        "ok": ok,
        "status": "done" if ok else "failed",
        "verified_steps": 1 if ok else 0,
        "elapsed_ms": 120.0,
    }


def test_missing_session_blocks_readiness():
    report = readiness_mod.readiness({})

    assert report["passed"] is False
    assert "local_operation_field_session_missing" in report["blockers"]
    assert any("執行：python scripts/local_operation_field_session.py" in item for item in report["next_actions"])


def test_dry_run_is_not_field_evidence():
    report = readiness_mod.readiness({
        "mode": "dry_run",
        "sent_count": 0,
        "results": [_row("task-31")],
    })

    assert report["passed"] is False
    assert "local_operation_field_session_not_product_http" in report["blockers"]


def test_safe_tasks_pass_without_line_send():
    result = readiness_mod.readiness({
        "mode": "product_http",
        "client_mode": "fast",
        "selected_count": 5,
        "sent_count": 5,
        "include_send": False,
        "results": [_row(task_id) for task_id in readiness_mod.REQUIRED_SAFE_TASK_IDS],
    })

    assert result["passed"] is True
    assert result["send_tested"] is False
    assert result["blockers"] == []
    assert "line_send_not_tested_optional_high_risk" in result["warnings"]
    assert all(row["passed"] for row in result["safe_task_checks"])


def test_line_reply_draft_waiting_for_confirmation_counts_as_draft_passed():
    rows = [_row(task_id) for task_id in readiness_mod.REQUIRED_SAFE_TASK_IDS]
    rows[-1] = {
        **_row("task-35"),
        "intent": "line_reply_draft",
        "status": "需要你處理",
        "reason": "direct_line_reply_drafted",
        "verified_steps": 2,
    }

    result = readiness_mod.readiness({
        "mode": "product_http",
        "client_mode": "fast",
        "selected_count": 5,
        "sent_count": 5,
        "include_send": False,
        "results": rows,
    })

    assert result["passed"] is True
    task35 = result["safe_task_checks"][-1]
    assert task35["id"] == "task-35"
    assert task35["completed"] is True
    assert task35["passed"] is True
    assert result["send_tested"] is False


def test_failed_safe_task_blocks_readiness():
    rows = [_row(task_id) for task_id in readiness_mod.REQUIRED_SAFE_TASK_IDS]
    rows[2] = _row("task-33", ok=False)

    result = readiness_mod.readiness({
        "mode": "product_http",
        "sent_count": 5,
        "results": rows,
    })

    assert result["passed"] is False
    assert "required_local_task_not_passed:task-33" in result["blockers"]


def test_missing_line_visible_tasks_suggests_disposable_chat():
    rows = [_row(task_id) for task_id in ("task-31", "task-32", "task-33")]

    result = readiness_mod.readiness({
        "mode": "product_http",
        "sent_count": 3,
        "results": rows,
    })

    assert result["passed"] is False
    assert "required_local_task_not_passed:task-34" in result["blockers"]
    assert "required_local_task_not_passed:task-35" in result["blockers"]
    next_actions = "\n".join(result["next_actions"])
    assert "一次性 LINE 測試聊天室" in next_actions
    assert "--i-understand-line-visible" in next_actions


def test_partial_or_unverified_safe_task_blocks_readiness():
    rows = [_row(task_id) for task_id in readiness_mod.REQUIRED_SAFE_TASK_IDS]
    rows[0] = {
        **_row("task-31"),
        "status": "部分完成",
        "verified_steps": 0,
        "reason": "target_not_foreground",
    }

    result = readiness_mod.readiness({
        "mode": "product_http",
        "sent_count": 5,
        "results": rows,
    })

    assert result["passed"] is False
    first = result["safe_task_checks"][0]
    assert first["completed"] is False
    assert first["verified_steps"] == 0
    assert "required_local_task_not_passed:task-31" in result["blockers"]


def test_web_preflight_failure_suggests_runtime_restart():
    rows = [_row(task_id) for task_id in readiness_mod.REQUIRED_SAFE_TASK_IDS]
    rows[0] = {
        **_row("task-31"),
        "status": "部分完成",
        "verified_steps": 0,
        "reason": "web_preflight_open_failed:target_not_foreground",
    }

    result = readiness_mod.readiness({
        "mode": "product_http",
        "sent_count": 5,
        "results": rows,
    })

    assert any("重啟小言 runtime" in item for item in result["next_actions"])


def test_line_send_can_be_recorded_as_optional_evidence():
    result = readiness_mod.readiness({
        "mode": "product_http",
        "sent_count": 6,
        "include_send": True,
        "results": [
            *[_row(task_id) for task_id in readiness_mod.REQUIRED_SAFE_TASK_IDS],
            _row("task-36"),
        ],
    })

    assert result["passed"] is True
    assert result["send_tested"] is True
    assert result["warnings"] == []


def test_main_writes_report(tmp_path, monkeypatch):
    source = tmp_path / "run.json"
    output = tmp_path / "readiness.json"
    source.write_text(json.dumps({
        "mode": "product_http",
        "sent_count": 5,
        "results": [_row(task_id) for task_id in readiness_mod.REQUIRED_SAFE_TASK_IDS],
    }), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", [
        "local_operation_field_readiness.py",
        "--input", str(source),
        "--output", str(output),
    ])

    assert readiness_mod.main() == 0

    written = json.loads(output.read_text(encoding="utf-8"))
    assert written["passed"] is True
