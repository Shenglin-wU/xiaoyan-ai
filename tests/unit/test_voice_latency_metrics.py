from __future__ import annotations


def test_voice_latency_summary_reports_p50_p95_and_failure_rate(monkeypatch, tmp_path):
    from app import paths
    from app.voice import latency_metrics as metrics

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)
    for latency, success in ((0.2, True), (0.4, True), (1.0, False), (2.0, True)):
        metrics.record_recognition(
            success=success,
            timing={"queue_wait_s": 0.1, "stt_elapsed_s": latency},
            race={"results": [
                {"source": "cloud:stt", "latency_s": latency, "ok": success},
                {"source": "local", "latency_s": latency + 0.2, "ok": True},
            ]},
            source="cloud:stt",
            reason="ok" if success else "timeout",
            capture_mode="physical_mic",
        )
    metrics.record_response(text_to_response_ms=800, response_to_tts_ms=250,
                            request_to_first_token_ms=310,
                            request_to_first_sentence_ms=470,
                            capture_mode="physical_mic")

    summary = metrics.summary()

    assert summary["recognition_count"] == 4
    assert summary["recognition_failure_rate"] == 0.25
    assert summary["metrics"]["speech_end_to_text_ms"]["p50_ms"] == 500.0
    assert summary["metrics"]["speech_end_to_text_ms"]["p95_ms"] == 2100.0
    assert summary["metrics"]["cloud_stt_ms"]["samples"] == 4
    assert summary["metrics"]["local_stt_ms"]["samples"] == 4
    assert summary["metrics"]["request_to_first_token_ms"]["p95_ms"] == 310.0
    dumped = (tmp_path / "voice_latency.jsonl").read_text(encoding="utf-8")
    assert "transcript" not in dumped
    assert "audio" not in dumped


def test_voice_latency_groups_anonymous_metrics_by_device(monkeypatch, tmp_path):
    from app import paths
    from app.voice import latency_metrics as metrics

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)
    for latency, success in ((0.2, True), (0.8, False)):
        metrics.record_recognition(
            success=success,
            timing={"stt_elapsed_s": latency},
            source="cloud:stt",
            reason="ok" if success else "low_confidence",
            capture_mode="physical_mic",
            device_id="abc123",
        )

    summary = metrics.device_summary()

    assert summary["device_count"] == 1
    assert summary["devices"][0]["device_id"] == "abc123"
    assert summary["devices"][0]["failure_rate"] == 0.5
    assert summary["devices"][0]["speech_end_to_text_p95_ms"] == 800.0


def test_voice_latency_ignores_corrupt_rows(monkeypatch, tmp_path):
    from app import paths
    from app.voice import latency_metrics as metrics

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)
    (tmp_path / "voice_latency.jsonl").write_text("not-json\n", encoding="utf-8")

    assert metrics.summary()["event_count"] == 0


def test_voice_score_excludes_non_physical_capture_modes(monkeypatch, tmp_path):
    from app import paths
    from app.voice import latency_metrics as metrics

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)
    metrics.record_recognition(
        success=True, timing={"stt_elapsed_s": 0.1}, capture_mode="synthetic")
    metrics.record_response(response_to_tts_ms=20, capture_mode="web_speech")
    metrics.record_recognition(
        success=True, timing={"stt_elapsed_s": 0.2}, capture_mode="physical_mic")

    summary = metrics.summary()

    assert summary["recognition_count"] == 1
    assert summary["event_count"] == 1
    assert summary["excluded_non_physical_events"] == 2


def test_voice_score_excludes_previous_release_physical_rows(monkeypatch, tmp_path):
    from app import paths
    from app.voice import latency_metrics as metrics
    import json

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)
    (tmp_path / "voice_latency.jsonl").write_text(json.dumps({
        "kind": "recognition",
        "release_version": "0.0.1",
        "success": False,
        "capture_mode": "physical_mic",
        "metrics": {"speech_end_to_text_ms": 9999},
    }) + "\n", encoding="utf-8")
    metrics.record_recognition(
        success=True, timing={"stt_elapsed_s": 0.2}, capture_mode="physical_mic")

    summary = metrics.summary()

    assert summary["recognition_count"] == 1
    assert summary["recognition_failure_rate"] == 0.0
    assert summary["metrics"]["speech_end_to_text_ms"]["p95_ms"] == 200.0
    assert summary["excluded_non_physical_events"] == 1
    assert summary["release_version"] == metrics.RELEASE_VERSION


def test_voice_score_excludes_legacy_unversioned_physical_rows(monkeypatch, tmp_path):
    from app import paths
    from app.voice import latency_metrics as metrics
    import json

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)
    (tmp_path / "voice_latency.jsonl").write_text(json.dumps({
        "kind": "recognition",
        "release_version": None,
        "success": True,
        "capture_mode": "physical_mic",
        "metrics": {"speech_end_to_text_ms": 300},
    }) + "\n", encoding="utf-8")

    summary = metrics.summary()

    assert summary["recognition_count"] == 0
    assert summary["legacy_unversioned_events"] == 1
    assert summary["using_legacy_unversioned_fallback"] is False
    assert summary["metrics"] == {}


def test_voice_score_prefers_explicit_current_release_over_legacy_fallback(monkeypatch, tmp_path):
    from app import paths
    from app.voice import latency_metrics as metrics
    import json

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)
    (tmp_path / "voice_latency.jsonl").write_text(json.dumps({
        "kind": "recognition",
        "release_version": None,
        "success": True,
        "capture_mode": "physical_mic",
        "metrics": {"speech_end_to_text_ms": 5000},
    }) + "\n", encoding="utf-8")
    metrics.record_recognition(
        success=True, timing={"stt_elapsed_s": 0.2}, capture_mode="physical_mic")

    summary = metrics.summary()

    assert summary["recognition_count"] == 1
    assert summary["legacy_unversioned_events"] == 1
    assert summary["using_legacy_unversioned_fallback"] is False
    assert summary["metrics"]["speech_end_to_text_ms"]["p95_ms"] == 200.0


def test_voice_score_separates_ambient_ignored_from_recognition_failures(monkeypatch, tmp_path):
    from app import paths
    from app.voice import latency_metrics as metrics

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)
    metrics.record_recognition(
        success=False,
        timing={"stt_elapsed_s": 0.2},
        source="none",
        reason="no_stt_result",
        capture_mode="physical_mic",
    )
    metrics.record_recognition(
        success=True,
        timing={"stt_elapsed_s": 0.3},
        source="cloud:stt",
        reason="ok",
        capture_mode="physical_mic",
    )

    summary = metrics.summary()

    assert summary["event_count"] == 2
    assert summary["ambient_ignored_count"] == 1
    assert summary["recognition_count"] == 1
    assert summary["recognition_failures"] == 0
    assert summary["recognition_failure_rate"] == 0.0


def test_voice_response_records_tts_queue_failure_without_payload(monkeypatch, tmp_path):
    from app import paths
    from app.voice import latency_metrics as metrics

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)
    metrics.record_response(
        success=False,
        capture_mode="physical_mic",
        reason="tts_not_queued",
    )

    rows = metrics.events()
    assert rows[0]["kind"] == "response"
    assert rows[0]["success"] is False
    assert rows[0]["reason"] == "tts_not_queued"
    assert rows[0]["metrics"] == {}
    dumped = (tmp_path / "voice_latency.jsonl").read_text(encoding="utf-8")
    assert "transcript" not in dumped
    assert "audio" not in dumped


def test_voice_response_summary_reports_tts_reasons_without_text(monkeypatch, tmp_path):
    from app import paths
    from app.voice import latency_metrics as metrics

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)
    metrics.record_response(
        text_to_response_ms=120,
        response_to_tts_ms=240,
        success=True,
        capture_mode="physical_mic",
        reason="ok",
    )
    metrics.record_response(
        success=False,
        capture_mode="typed",
        reason="tts_start_timeout",
    )

    summary = metrics.response_summary()

    assert summary["response_count"] == 2
    assert summary["success_count"] == 1
    assert summary["failure_count"] == 1
    assert summary["metrics"]["response_to_tts_ms"]["p95_ms"] == 240.0
    assert {"reason": "tts_start_timeout", "count": 1} in summary["reasons"]
    dumped = (tmp_path / "voice_latency.jsonl").read_text(encoding="utf-8")
    assert "spoken text" not in dumped
    assert "audio" not in dumped


def test_voice_response_summary_counts_physical_tts_start_gap(monkeypatch, tmp_path):
    from app import paths
    from app.voice import latency_metrics as metrics

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)
    metrics.record_response(
        text_to_response_ms=300,
        success=True,
        capture_mode="physical_mic",
    )
    metrics.record_response(
        response_to_tts_ms=180,
        success=True,
        capture_mode="physical_mic",
        reason="ok",
    )
    metrics.record_response(
        response_to_tts_ms=90,
        success=True,
        capture_mode="typed",
        reason="ok",
    )

    summary = metrics.response_summary()

    assert summary["physical_response_count"] == 2
    assert summary["physical_tts_start_samples"] == 1
    assert summary["physical_missing_tts_start_count"] == 1
