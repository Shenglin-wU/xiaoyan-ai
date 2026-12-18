from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest


_PATH = Path(__file__).resolve().parents[2] / "scripts" / "operation_speed_report.py"
_SPEC = importlib.util.spec_from_file_location("operation_speed_report", _PATH)
speed_report = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(speed_report)


@pytest.fixture(autouse=True)
def _no_local_operation_session(monkeypatch):
    monkeypatch.setattr(speed_report, "_local_operation_session_rows", lambda: [])
    monkeypatch.setattr(
        speed_report.quality_session,
        "matches",
        lambda row: row.get("quality_session_id") == "current",
    )


def _row(route: str, intent: str, elapsed: int, *, success: bool = True,
         field: bool = True, version: str | None = None) -> dict:
    effective_version = version if version is not None else speed_report.quality_metrics.RELEASE_VERSION
    return {
        "kind": "task_turn",
        "release_version": effective_version,
        "quality_session_id": "current" if effective_version == speed_report.quality_metrics.RELEASE_VERSION else "old",
        "field_evidence": field,
        "client_mode": "web" if field else "acceptance",
        "route": route,
        "intent": intent,
        "success": success,
        "metrics": {"total_elapsed_ms": elapsed},
    }


def test_operation_speed_report_splits_fast_and_tool_loop(monkeypatch):
    monkeypatch.setattr(speed_report.quality_metrics, "events", lambda limit=1000: [
        _row("direct_local", "direct_time", 50),
        _row("deterministic_tool", "youtube_play", 900),
        _row("tool_loop", "browser_task", 12000),
        _row("tool_loop", "browser_task", 15000, success=False),
        _row("direct", "wake_greeting", 100),
        _row("tool_loop", "acceptance_only", 1, field=False),
        _row("tool_loop", "old_release", 1, version="0.0.1"),
    ])

    report = speed_report.build_report()

    assert report["task_samples"] == 5
    assert report["fast_route_count"] == 3
    assert report["tool_loop_count"] == 2
    assert report["fast_route_coverage"] == 0.6
    assert report["fast_route_latency"]["p95_ms"] == 900.0
    assert report["tool_loop_latency"]["p95_ms"] == 15000.0
    tool_loop = next(row for row in report["route_breakdown"] if row["route"] == "tool_loop")
    assert tool_loop["success_rate"] == 0.5
    assert any(item["intent"] == "browser_task" for item in report["slow_intents"])
    slow_pair = report["slow_route_intents"][0]
    assert slow_pair["route"] == "tool_loop"
    assert slow_pair["intent"] == "browser_task"
    assert any(
        item["route"] == "tool_loop" and item["intent"] == "browser_task"
        for item in report["route_intent_breakdown"]
    )
    assert any("route-intent" in item for item in report["next_actions"])
    assert any("deterministic/direct 覆蓋率" in item for item in report["next_actions"])
    assert any("tool_loop" in item for item in report["next_actions"])
    assert "critical_local_operations" in report
    assert "line_read" in report["critical_local_operations"]["missing_groups"]
    assert report["privacy"] == "counts_and_timings_only_no_messages_urls_accounts_paths_or_payloads"


def test_operation_speed_report_tracks_critical_local_operations(monkeypatch):
    monkeypatch.setattr(speed_report.quality_metrics, "events", lambda limit=1000: [
        _row("direct_local", "direct_open_app", 120),
        _row("deterministic_tool", "direct_open_file_manager", 150),
        _row("deterministic_tool", "direct_open_path", 180),
        _row("deterministic_tool", "direct_open_common_folder", 170),
        _row("deterministic_tool", "direct_open_any_local_item", 240),
        _row("deterministic_tool", "direct_open_named_local_item", 260),
        _row("deterministic_tool", "direct_line_read", 500),
        _row("deterministic_tool", "direct_line_reply_drafted", 700),
        _row("deterministic_tool", "direct_line_reply_sent", 200),
    ])

    report = speed_report.build_report()
    critical = report["critical_local_operations"]

    assert critical["missing_groups"] == []
    assert critical["slow_groups"] == []
    assert set(critical["covered_groups"]) == {
        "file_manager",
        "line_read",
        "line_reply",
        "line_reply_send",
        "open_app",
        "open_folder",
        "open_local_item",
        "open_path",
    }
    assert critical["required_groups"] == [
        "file_manager",
        "line_read",
        "line_reply",
        "open_app",
        "open_folder",
        "open_local_item",
        "open_path",
    ]
    assert critical["optional_high_risk_groups"] == ["line_reply_send"]
    assert critical["optional_high_risk_missing_groups"] == []
    line_read = next(item for item in critical["items"] if item["group"] == "line_read")
    assert line_read["covered"] is True
    assert line_read["fast_route_only"] is True
    assert line_read["p95_ms"] == 500.0
    assert not any("critical local operations" in item for item in report["next_actions"])


def test_operation_speed_report_uses_local_operation_session_for_critical_coverage(monkeypatch):
    monkeypatch.setattr(speed_report.quality_metrics, "events", lambda limit=1000: [
        _row("deterministic_tool", "direct_open_app", 9000),
    ])
    monkeypatch.setattr(speed_report, "_local_operation_session_rows", lambda: [
        {
            "source": "local_operation_field_session",
            "field_evidence": True,
            "release_version": speed_report.quality_metrics.RELEASE_VERSION,
            "success": True,
            "route": "direct_local",
            "intent": "direct_open_app",
            "metrics": {"total_elapsed_ms": 6000},
            "task_id": "task-31",
            "verified_steps": 1,
        },
        {
            "source": "local_operation_field_session",
            "field_evidence": True,
            "release_version": speed_report.quality_metrics.RELEASE_VERSION,
            "success": True,
            "route": "direct_local",
            "intent": "direct_open_common_folder",
            "metrics": {"total_elapsed_ms": 500},
            "task_id": "task-32",
            "verified_steps": 1,
        },
        {
            "source": "local_operation_field_session",
            "field_evidence": True,
            "release_version": speed_report.quality_metrics.RELEASE_VERSION,
            "success": True,
            "route": "direct_local",
            "intent": "direct_open_named_local_item",
            "metrics": {"total_elapsed_ms": 1900},
            "task_id": "task-33",
            "verified_steps": 1,
        },
    ])

    report = speed_report.build_report()
    critical = report["critical_local_operations"]

    assert report["task_samples"] == 1
    assert report["local_operation_session_samples"]["count"] == 3
    assert report["local_operation_session_samples"]["passed_count"] == 3
    assert "open_app" in critical["covered_groups"]
    assert "open_folder" in critical["covered_groups"]
    assert "open_local_item" in critical["covered_groups"]
    assert "open_app" not in critical["missing_groups"]
    assert "open_app" in critical["local_session_override_groups"]
    open_app = next(item for item in critical["items"] if item["group"] == "open_app")
    assert open_app["p95_ms"] == 6000.0
    assert open_app["max_ms"] == 6000.0


def test_operation_speed_report_counts_line_reply_draft_waiting_confirmation_as_success():
    assert speed_report._is_expected_local_session_completion("task-35", {
        "status": "需要你處理",
        "reason": "direct_line_reply_drafted",
    }) is True
    assert speed_report._is_expected_local_session_completion("task-35", {
        "status": "需要你處理",
        "reason": "direct_line_reply_failed",
    }) is False


def test_operation_speed_report_suppresses_slow_intent_when_fresher_local_session_is_ready(monkeypatch):
    monkeypatch.setattr(speed_report.quality_metrics, "events", lambda limit=1000: [
        _row("deterministic_tool", "direct_open_app", 9000),
        _row("deterministic_tool", "direct_open_app", 8500),
    ])
    monkeypatch.setattr(speed_report, "_local_operation_session_rows", lambda: [
        {
            "source": "local_operation_field_session",
            "field_evidence": True,
            "release_version": speed_report.quality_metrics.RELEASE_VERSION,
            "success": True,
            "route": "direct_local",
            "intent": "direct_open_app",
            "metrics": {"total_elapsed_ms": 250},
            "task_id": "task-31",
            "verified_steps": 1,
        },
    ])

    report = speed_report.build_report()

    assert report["slow_intents"] == []
    assert report["slow_route_intents"] == []
    assert not any("direct_open_app" in item for item in report["next_actions"])
    open_app = next(
        item for item in report["critical_local_operations"]["items"]
        if item["group"] == "open_app"
    )
    assert open_app["latency_ready"] is True


def test_operation_speed_report_flags_slow_or_tool_loop_critical_operation(monkeypatch):
    monkeypatch.setattr(speed_report.quality_metrics, "events", lambda limit=1000: [
        _row("tool_loop", "direct_line_read_window_not_line", 9000),
        _row("deterministic_tool", "direct_line_reply_drafted", 800),
    ])

    report = speed_report.build_report()
    critical = report["critical_local_operations"]
    line_read = next(item for item in critical["items"] if item["group"] == "line_read")

    assert line_read["covered"] is True
    assert line_read["fast_route_only"] is False
    assert "line_read" in critical["slow_groups"]
    assert "open_app" in critical["missing_groups"]
    assert any("關鍵本機操作延遲" in item for item in report["next_actions"])
    assert any("關鍵本機操作實機樣本" in item for item in report["next_actions"])


def test_line_reply_send_is_optional_high_risk_not_release_blocker(monkeypatch):
    monkeypatch.setattr(speed_report.quality_metrics, "events", lambda limit=1000: [
        _row("direct_local", "direct_open_app", 120),
        _row("deterministic_tool", "direct_open_file_manager", 150),
        _row("deterministic_tool", "direct_open_path", 180),
        _row("deterministic_tool", "direct_open_common_folder", 170),
        _row("deterministic_tool", "direct_open_any_local_item", 240),
        _row("deterministic_tool", "direct_line_read", 500),
        _row("deterministic_tool", "direct_line_reply_drafted", 700),
    ])

    report = speed_report.build_report()
    critical = report["critical_local_operations"]

    assert "line_reply_send" not in critical["missing_groups"]
    assert critical["optional_high_risk_missing_groups"] == ["line_reply_send"]
    assert not any("line_reply_send" in item for item in report["next_actions"])


def test_operation_speed_report_excludes_legacy_field_rows(monkeypatch):
    monkeypatch.setattr(speed_report.quality_metrics, "events", lambda limit=1000: [
        _row("deterministic_tool", "weather_direct", 200, version=""),
        _row("direct_local", "time", 80, version=""),
        _row("tool_loop", "acceptance", 50, field=False, version=None),
    ])

    report = speed_report.build_report()

    assert report["task_samples"] == 0
    assert report["fast_route_count"] == 0
    assert report["fast_route_coverage"] is None
    assert report["using_legacy_unversioned_fallback"] is False


def test_operation_speed_report_prefers_explicit_current_release_rows(monkeypatch):
    monkeypatch.setattr(speed_report.quality_metrics, "events", lambda limit=1000: [
        _row("direct_local", "direct_time", 80, version=""),
        _row("tool_loop", "old_unversioned_tool_loop", 20000, version=""),
        _row("deterministic_tool", "weather_direct", 200, version=speed_report.quality_metrics.RELEASE_VERSION),
        _row("direct_local", "direct_date", 30, version=speed_report.quality_metrics.RELEASE_VERSION),
        _row("tool_loop", "old_release", 1, version="0.0.1"),
    ])

    report = speed_report.build_report()

    assert report["task_samples"] == 2
    assert report["fast_route_count"] == 2
    assert report["tool_loop_count"] == 0
    assert report["using_legacy_unversioned_fallback"] is False
    assert report["legacy_unversioned_excluded"] == 2
    assert all(
        row["intent"] != "old_unversioned_tool_loop"
        for row in report["intent_breakdown"]
    )


def test_operation_speed_report_main_writes_report(monkeypatch, tmp_path):
    monkeypatch.setattr(speed_report, "ROOT", tmp_path)
    monkeypatch.setattr(speed_report.quality_metrics, "events", lambda limit=1000: [
        _row("direct_local", "time", 10),
    ])

    assert speed_report.main([]) == 0

    output = tmp_path / "reports" / "operation-speed-report.json"
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["task_samples"] == 1
    assert payload["fast_route_count"] == 1
