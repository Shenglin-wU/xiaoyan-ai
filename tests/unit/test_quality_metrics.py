from __future__ import annotations

import json

from app.agent import progress
from app.runtime import quality_metrics as qm


def _field(intent: str, **extra) -> dict:
    return {"intent": intent, "quality_client_mode": "web", **extra}


def _done_result(*, elapsed: int = 1200, verified: bool = True,
                 route: str = "tool_loop") -> dict:
    return {
        "status": progress.DONE,
        "friendly_message": "sensitive conversational text",
        "metrics": {"total_elapsed_ms": elapsed, "tool_calls": 1,
                    "provider_latency_ms": 200},
        "steps": [{"tool": "browser_click", "success": True, "verified": verified,
                   "summary": "https://secret.example/?token=raw-token"}],
        "meta": {"route": route},
    }


def test_record_turn_is_privacy_safe_and_summarizes(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)

    qm.record_turn(_done_result(), _field(
        "open website", goal="contains private user wording"))
    qm.record_turn({"status": progress.FAILED, "friendly_message": "private",
                    "metrics": {"total_elapsed_ms": 4000},
                    "steps": [{"tool": "browser_click", "success": False,
                               "verified": False, "error_type": "stale_element_ref"}]},
                   _field("open website"))

    summary = qm.summary()
    dumped = (tmp_path / "quality_metrics.jsonl").read_text(encoding="utf-8")
    assert summary["task_count"] == 2
    assert summary["task_success_rate"] == 0.5
    assert summary["verified_action_rate"] == 1.0
    assert summary["timings"]["total_elapsed_ms"]["p95_ms"] == 4000
    assert summary["top_errors"][0] == {"error_type": "stale_element_ref", "count": 1}
    assert "sensitive conversational text" not in dumped
    assert "secret.example" not in dumped
    assert "raw-token" not in dumped
    assert "private user wording" not in dumped


def test_scorecard_refuses_score_when_samples_are_insufficient(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    monkeypatch.setattr("app.voice.latency_metrics.summary", lambda: {
        "recognition_count": 2, "recognition_failure_rate": 0.0, "metrics": {}})
    qm.record_turn(_done_result(), _field("test"))

    scorecard = qm.scorecard()

    assert scorecard["measured_score"] is None
    assert scorecard["evidence_ready"] is False
    assert scorecard["release_gate_passed"] is False


def test_scorecard_reaches_target_only_with_enough_passing_evidence(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    intents = ["open_app", "weather", "document", "browser_task", "file_task"]
    routes = ["tool_loop", "deterministic", "direct_local"]
    for index in range(30):
        qm.record_turn(_done_result(elapsed=2000, verified=True,
                                    route=routes[index % len(routes)]),
                       _field(intents[index % len(intents)]))
    monkeypatch.setattr("app.voice.latency_metrics.summary", lambda: {
        "recognition_count": 20,
        "recognition_failure_rate": 0.0,
        "metrics": {
            "speech_end_to_text_ms": {"samples": 20, "p95_ms": 1800},
            "response_to_tts_ms": {"samples": 10, "p95_ms": 400},
        },
    })

    scorecard = qm.scorecard()

    assert scorecard["evidence_ready"] is True
    assert scorecard["measured_score"] == 100.0
    assert scorecard["release_gate_passed"] is True


def test_scorecard_rejects_repeated_homogeneous_samples(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    for _ in range(30):
        qm.record_turn(_done_result(elapsed=1000), _field("open_app"))
    monkeypatch.setattr("app.voice.latency_metrics.summary", lambda: {
        "recognition_count": 20, "recognition_failure_rate": 0.0,
        "metrics": {
            "speech_end_to_text_ms": {"samples": 20, "p95_ms": 1000},
            "response_to_tts_ms": {"samples": 10, "p95_ms": 300},
        },
    })

    scorecard = qm.scorecard()

    assert scorecard["evidence_ready"] is False
    assert scorecard["measured_score"] is None
    assert "distinct_intents" in scorecard["missing_evidence"]
    assert "distinct_routes" in scorecard["missing_evidence"]


def test_quality_log_rows_are_valid_json(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    qm.record_turn(_done_result(), _field("開啟 網站"))

    row = json.loads((tmp_path / "quality_metrics.jsonl").read_text(encoding="utf-8"))
    assert row["intent"] == "unknown"
    assert row["privacy"] if "privacy" in row else True


def test_scorecard_excludes_explicit_automated_clients(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    qm.record_turn(_done_result(), {
        "intent": "open_app",
        "quality_source": "local",
        "quality_client_mode": "acceptance",
    })
    qm.record_turn(_done_result(), {
        "intent": "weather",
        "quality_source": "local",
        "quality_client_mode": "voice_direct",
    })

    summary = qm.summary()

    assert summary["task_count"] == 1
    assert summary["excluded_non_field_events"] == 1
    row = json.loads((tmp_path / "quality_metrics.jsonl").read_text(
        encoding="utf-8").splitlines()[0])
    assert row["field_evidence"] is False
    assert "friendly_message" not in row


def test_scorecard_excludes_unknown_client_modes(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    qm.record_turn(_done_result(), {"intent": "open_app"})
    qm.record_turn(_done_result(), {
        "intent": "weather", "quality_client_mode": "unregistered_client"})
    qm.record_turn(_done_result(), _field("document"))

    summary = qm.summary()

    assert summary["task_count"] == 1
    assert summary["excluded_non_field_events"] == 2


def test_scorecard_excludes_legacy_rows_without_field_evidence(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    log = tmp_path / "quality_metrics.jsonl"
    log.write_text(json.dumps({
        "kind": "task_turn",
        "intent": "legacy",
        "route": "tool_loop",
        "status": progress.DONE,
        "success": True,
        "executed_steps": 1,
        "verified_steps": 1,
        "metrics": {"total_elapsed_ms": 100},
    }) + "\n", encoding="utf-8")
    qm.record_turn(_done_result(), _field("document"))

    summary = qm.summary()

    assert summary["task_count"] == 1
    assert summary["excluded_non_field_events"] == 1
    assert summary["intent_mix"] == [{"intent": "document", "count": 1}]


def test_scorecard_excludes_previous_release_field_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    log = tmp_path / "quality_metrics.jsonl"
    old_row = {
        "kind": "task_turn",
        "release_version": "0.0.1",
        "intent": "legacy",
        "route": "tool_loop",
        "status": progress.DONE,
        "success": True,
        "field_evidence": True,
        "client_mode": "web",
        "executed_steps": 1,
        "verified_steps": 1,
        "metrics": {"total_elapsed_ms": 100},
    }
    log.write_text(json.dumps(old_row) + "\n", encoding="utf-8")
    qm.record_turn(_done_result(), _field("document"))

    summary = qm.summary()

    assert summary["task_count"] == 1
    assert summary["excluded_non_field_events"] == 1
    assert summary["release_version"] == qm.RELEASE_VERSION
    assert summary["intent_mix"] == [{"intent": "document", "count": 1}]


def test_scorecard_excludes_legacy_unversioned_product_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    log = tmp_path / "quality_metrics.jsonl"
    legacy_row = {
        "kind": "task_turn",
        "release_version": None,
        "intent": "weather_direct",
        "route": "deterministic_tool",
        "status": progress.DONE,
        "success": True,
        "field_evidence": True,
        "client_mode": "fast",
        "tool_steps": 1,
        "executed_steps": 1,
        "verified_steps": 1,
        "metrics": {"total_elapsed_ms": 100},
    }
    log.write_text(json.dumps(legacy_row) + "\n", encoding="utf-8")

    summary = qm.summary()

    assert summary["task_count"] == 0
    assert summary["legacy_unversioned_events"] == 1
    assert summary["using_legacy_unversioned_fallback"] is False
    assert summary["intent_mix"] == []


def test_scorecard_prefers_explicit_current_release_over_legacy_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    log = tmp_path / "quality_metrics.jsonl"
    legacy_row = {
        "kind": "task_turn",
        "release_version": None,
        "intent": "legacy_slow",
        "route": "tool_loop",
        "status": progress.DONE,
        "success": True,
        "field_evidence": True,
        "client_mode": "fast",
        "tool_steps": 1,
        "executed_steps": 1,
        "verified_steps": 1,
        "metrics": {"total_elapsed_ms": 60000},
    }
    log.write_text(json.dumps(legacy_row) + "\n", encoding="utf-8")
    qm.record_turn(_done_result(elapsed=200, route="direct_local"), _field("current_fast"))

    summary = qm.summary()

    assert summary["task_count"] == 1
    assert summary["legacy_unversioned_events"] == 1
    assert summary["using_legacy_unversioned_fallback"] is False
    assert summary["intent_mix"] == [{"intent": "current_fast", "count": 1}]
    assert summary["timings"]["total_elapsed_ms"]["p95_ms"] == 200.0


def test_registered_product_client_modes_count_as_field_evidence(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    for mode in ("web", "fast", "voice_direct", "remote_relay"):
        qm.record_turn(_done_result(), {
            "intent": mode, "quality_client_mode": mode})

    rows = qm.events()

    assert len(rows) == 4
    assert all(row["field_evidence"] is True for row in rows)


def test_summary_requires_matching_commit_and_session(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    qm.record_turn(_done_result(), _field("current"))
    current = qm.quality_session.current(create=False)
    row = json.loads((tmp_path / "quality_metrics.jsonl").read_text(encoding="utf-8"))
    row["git_commit"] = "deadbee"
    with (tmp_path / "quality_metrics.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")

    summary = qm.summary()

    assert current and summary["task_count"] == 1
    assert summary["git_commit"] == current["git_commit"]
    assert summary["quality_session_id"] == current["quality_session_id"]


def test_route_classification_distinguishes_direct_and_deterministic_tools(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    qm.record_turn({
        "status": progress.DONE,
        "metrics": {"total_elapsed_ms": 10},
        "steps": [],
        "meta": {"tool_loop": False},
    }, _field("time"))
    qm.record_turn({
        "status": progress.DONE,
        "metrics": {"total_elapsed_ms": 20},
        "steps": [{"tool": "weather", "success": True, "verified": True}],
        "meta": {"tool_loop": False},
    }, _field("weather"))

    rows = qm.events()

    assert [row["route"] for row in rows] == ["direct_local", "deterministic_tool"]


def test_direct_route_records_safe_reason_as_intent(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)

    qm.record_turn({
        "status": progress.DONE,
        "metrics": {"total_elapsed_ms": 10},
        "steps": [{"tool": "desktop_open_app", "success": True, "verified": True}],
        "meta": {"tool_loop": False, "reason": "direct_open_app", "app_name": "LINE"},
    }, _field("open_app", contact="private", path="C:/Users/private/file.txt"))

    row = qm.events()[0]

    assert row["intent"] == "direct_open_app"
    dumped = (tmp_path / "quality_metrics.jsonl").read_text(encoding="utf-8")
    assert "LINE" not in dumped
    assert "private" not in dumped
    assert "C:/Users" not in dumped


def test_request_id_is_hashed_without_persisting_raw_value(monkeypatch, tmp_path):
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    raw_request_id = "private-request-id"

    result = _done_result()
    qm.record_turn(result, _field("open_app"), request_id=raw_request_id)

    row = qm.events()[0]
    dumped = (tmp_path / "quality_metrics.jsonl").read_text(encoding="utf-8")
    assert row["request_correlation_id"]
    assert raw_request_id not in dumped
    assert "request_id" not in result.get("meta", {})


def test_each_turn_keeps_its_status(monkeypatch, tmp_path):
    """Statuses are Chinese words and the label cleaner keeps ASCII only: every row since
    the file began said 「unknown」, so a failed turn could not be told from one waiting on
    the owner (2026-11-09)."""
    monkeypatch.setattr(qm.paths, "LOGS_PATH", tmp_path)
    for status in (progress.DONE, progress.PARTIAL, progress.FAILED, progress.CANCELLED,
                   progress.NEEDS_USER_ATTENTION):
        qm.record_turn({"status": status, "steps": [], "metrics": {}}, _field("x"))
    rows = [json.loads(line) for line in (tmp_path / "quality_metrics.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["status"] for r in rows] == ["done", "partial", "failed", "cancelled", "needs_user"]
