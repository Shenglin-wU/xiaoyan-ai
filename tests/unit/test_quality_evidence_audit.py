from __future__ import annotations

import json
import pytest

from scripts import quality_evidence_audit as qea


@pytest.fixture(autouse=True)
def _active_quality_session(monkeypatch):
    monkeypatch.setattr(
        qea.quality_session,
        "matches",
        lambda row: str(row.get("release_version") or "")
        == str(qea.quality_metrics.RELEASE_VERSION),
    )


def test_audit_counts_only_field_evidence_and_physical_voice(monkeypatch):
    monkeypatch.setattr(qea.quality_metrics, "events", lambda limit=1000: [
        {
            "kind": "task_turn",
            "release_version": qea.quality_metrics.RELEASE_VERSION,
            "field_evidence": True,
            "client_mode": "voice_direct",
            "route": "deterministic_tool",
            "intent": "open_website",
            "metrics": {"total_elapsed_ms": 1200},
        },
        {
            "kind": "task_turn",
            "client_mode": "acceptance",
            "route": "tool_loop",
            "intent": "test",
            "metrics": {"total_elapsed_ms": 300},
        },
    ])
    monkeypatch.setattr(qea.latency_metrics, "events", lambda limit=500: [
        {
            "kind": "recognition",
            "release_version": qea.quality_metrics.RELEASE_VERSION,
            "capture_mode": "physical_mic",
            "metrics": {"speech_end_to_text_ms": 900},
        },
        {
            "kind": "response",
            "release_version": qea.quality_metrics.RELEASE_VERSION,
            "capture_mode": "physical_mic",
            "metrics": {"response_to_tts_ms": 200},
        },
        {
            "kind": "recognition",
            "capture_mode": "web_speech",
            "metrics": {"speech_end_to_text_ms": 200},
        },
    ])
    monkeypatch.setattr(qea.latency_metrics, "response_summary", lambda: {
        "response_count": 1,
        "success_count": 1,
        "failure_count": 0,
        "metrics": {"response_to_tts_ms": {"samples": 1, "p95_ms": 200}},
        "reasons": [{"reason": "ok", "count": 1}],
        "capture_modes": [{"capture_mode": "physical_mic", "count": 1}],
        "privacy": "timings_and_reason_codes_only_no_text_or_audio",
    })

    result = qea.audit()

    assert result["task_events"]["total"] == 2
    assert result["task_events"]["counted"] == 1
    assert result["task_events"]["excluded"] == 1
    assert result["task_events"]["excluded_previous_release"] == 0
    assert result["task_events"]["counted_routes"] == [
        {"route": "deterministic_tool", "count": 1}
    ]
    assert result["voice_events"]["total"] == 3
    assert result["voice_events"]["counted_physical"] == 2
    assert result["voice_events"]["physical_response_count"] == 1
    assert result["voice_events"]["all_response_count"] == 1
    assert result["voice_events"]["excluded_non_physical"] == 1
    assert result["voice_events"]["excluded_previous_release"] == 0
    assert result["voice_events"]["response_capture_modes"] == [
        {"capture_mode": "physical_mic", "count": 1}
    ]
    assert result["voice_events"]["missing_speech_end_to_text_ms"] == 0
    assert result["voice_events"]["missing_response_to_tts_ms"] == 0
    assert result["voice_events"]["tts_response_diagnostic"]["response_count"] == 1
    dumped = json.dumps(result, ensure_ascii=False)
    assert "transcript" not in dumped
    assert "audio_payload" not in dumped
    assert result["privacy"] == "counts_only_no_messages_audio_urls_accounts_paths_or_payloads"


def test_audit_reports_missing_timings(monkeypatch):
    monkeypatch.setattr(qea.quality_metrics, "events", lambda limit=1000: [
        {
            "kind": "task_turn",
            "release_version": qea.quality_metrics.RELEASE_VERSION,
            "field_evidence": True,
            "client_mode": "web",
            "route": "direct",
            "intent": "weather",
            "metrics": {},
        }
    ])
    monkeypatch.setattr(qea.latency_metrics, "events", lambda limit=500: [
        {"kind": "recognition", "release_version": qea.quality_metrics.RELEASE_VERSION,
         "capture_mode": "physical_mic", "metrics": {}},
        {"kind": "response", "release_version": qea.quality_metrics.RELEASE_VERSION,
         "capture_mode": "physical_mic", "metrics": {}},
    ])

    result = qea.audit()

    assert result["task_events"]["missing_total_elapsed_ms"] == 1
    assert result["voice_events"]["missing_speech_end_to_text_ms"] == 1
    assert result["voice_events"]["missing_response_to_tts_ms"] == 1
    assert any("total_elapsed_ms" in item for item in result["suggestions"])
    assert any("speech_end_to_text_ms" in item for item in result["suggestions"])
    assert any("response_to_tts_ms" in item for item in result["suggestions"])


def test_audit_reports_ambient_ignored_voice_events(monkeypatch):
    monkeypatch.setattr(qea.quality_metrics, "events", lambda limit=1000: [])
    monkeypatch.setattr(qea.latency_metrics, "events", lambda limit=500: [
        {
            "kind": "recognition",
            "release_version": qea.quality_metrics.RELEASE_VERSION,
            "capture_mode": "physical_mic",
            "success": False,
            "source": "none",
            "reason": "no_stt_result",
            "metrics": {"speech_end_to_text_ms": 430},
        },
    ])

    result = qea.audit()

    assert result["voice_events"]["ambient_ignored"] == 1


def test_audit_distinguishes_non_physical_tts_rows(monkeypatch):
    monkeypatch.setattr(qea.quality_metrics, "events", lambda limit=1000: [])
    monkeypatch.setattr(qea.latency_metrics, "events", lambda limit=500: [
        {"kind": "response", "release_version": qea.quality_metrics.RELEASE_VERSION,
         "capture_mode": "typed", "success": True,
         "metrics": {"response_to_tts_ms": 120}},
    ])

    result = qea.audit()

    assert result["voice_events"]["all_response_count"] == 1
    assert result["voice_events"]["physical_response_count"] == 0
    assert result["voice_events"]["response_capture_modes"] == [
        {"capture_mode": "typed", "count": 1}
    ]
    assert any("none count as physical_mic" in item for item in result["suggestions"])


def test_audit_reports_no_tts_response_rows(monkeypatch):
    monkeypatch.setattr(qea.quality_metrics, "events", lambda limit=1000: [])
    monkeypatch.setattr(qea.latency_metrics, "events", lambda limit=500: [
        {"kind": "recognition", "release_version": qea.quality_metrics.RELEASE_VERSION,
         "capture_mode": "physical_mic", "success": True,
         "metrics": {"speech_end_to_text_ms": 120}},
    ])

    result = qea.audit()

    assert result["voice_events"]["all_response_count"] == 0
    assert result["voice_events"]["physical_response_count"] == 0
    assert any("No TTS response rows" in item for item in result["suggestions"])
    assert any("/api/voice/diagnostics" in item for item in result["suggestions"])


def test_audit_includes_tts_response_diagnostic_summary(monkeypatch):
    monkeypatch.setattr(qea.quality_metrics, "events", lambda limit=1000: [])
    monkeypatch.setattr(qea.latency_metrics, "events", lambda limit=500: [
        {"kind": "response", "release_version": qea.quality_metrics.RELEASE_VERSION,
         "capture_mode": "typed", "success": False,
         "reason": "tts_start_timeout",
         "metrics": {}},
    ])
    monkeypatch.setattr(qea.latency_metrics, "response_summary", lambda: {
        "response_count": 1,
        "success_count": 0,
        "failure_count": 1,
        "metrics": {},
        "reasons": [{"reason": "tts_start_timeout", "count": 1}],
        "capture_modes": [{"capture_mode": "typed", "count": 1}],
        "privacy": "timings_and_reason_codes_only_no_text_or_audio",
    })

    result = qea.audit()

    diag = result["voice_events"]["tts_response_diagnostic"]
    assert diag["response_count"] == 1
    assert diag["failure_count"] == 1
    assert diag["reasons"] == [{"reason": "tts_start_timeout", "count": 1}]
    assert diag["capture_modes"] == [{"capture_mode": "typed", "count": 1}]


def test_main_writes_default_output_under_project_root(monkeypatch, tmp_path):
    monkeypatch.setattr(qea, "ROOT", tmp_path)
    monkeypatch.setattr(qea.quality_metrics, "events", lambda limit=1000: [])
    monkeypatch.setattr(qea.latency_metrics, "events", lambda limit=500: [])

    assert qea.main([]) == 0

    out = tmp_path / "reports" / "quality-evidence-audit.json"
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["task_events"]["total"] == 0
    assert payload["voice_events"]["total"] == 0


def test_audit_excludes_previous_release_field_and_voice_rows(monkeypatch):
    monkeypatch.setattr(qea.quality_metrics, "events", lambda limit=1000: [
        {
            "kind": "task_turn",
            "release_version": "0.0.1",
            "field_evidence": True,
            "client_mode": "web",
            "route": "tool_loop",
            "intent": "old",
            "metrics": {"total_elapsed_ms": 99999},
        },
        {
            "kind": "task_turn",
            "release_version": qea.quality_metrics.RELEASE_VERSION,
            "field_evidence": True,
            "client_mode": "web",
            "route": "direct_local",
            "intent": "current",
            "metrics": {"total_elapsed_ms": 100},
        },
    ])
    monkeypatch.setattr(qea.latency_metrics, "events", lambda limit=500: [
        {"kind": "recognition", "release_version": "0.0.1",
         "capture_mode": "physical_mic", "metrics": {"speech_end_to_text_ms": 99999}},
        {"kind": "recognition", "release_version": qea.quality_metrics.RELEASE_VERSION,
         "capture_mode": "physical_mic", "metrics": {"speech_end_to_text_ms": 100}},
    ])

    result = qea.audit()

    assert result["release_version"] == qea.quality_metrics.RELEASE_VERSION
    assert result["task_events"]["counted"] == 1
    assert result["task_events"]["excluded_previous_release"] == 1
    assert result["task_events"]["counted_intents"] == [{"intent": "current", "count": 1}]
    assert result["voice_events"]["counted_physical"] == 1
    assert result["voice_events"]["excluded_previous_release"] == 1


def test_audit_excludes_legacy_unversioned_product_evidence(monkeypatch):
    monkeypatch.setattr(qea.quality_metrics, "events", lambda limit=1000: [
        {
            "kind": "task_turn",
            "release_version": None,
            "field_evidence": True,
            "client_mode": "fast",
            "route": "deterministic_tool",
            "intent": "weather",
            "metrics": {"total_elapsed_ms": 100},
        },
        {
            "kind": "task_turn",
            "release_version": None,
            "field_evidence": False,
            "client_mode": "acceptance",
            "route": "tool_loop",
            "intent": "test",
            "metrics": {"total_elapsed_ms": 100},
        },
    ])
    monkeypatch.setattr(qea.latency_metrics, "events", lambda limit=500: [
        {"kind": "recognition", "release_version": None,
         "capture_mode": "physical_mic", "metrics": {"speech_end_to_text_ms": 100}},
        {"kind": "recognition", "release_version": None,
         "capture_mode": "web_speech", "metrics": {"speech_end_to_text_ms": 100}},
    ])

    result = qea.audit()

    assert result["task_events"]["counted"] == 0
    assert result["task_events"]["legacy_unversioned_counted"] == 0
    assert result["task_events"]["using_legacy_unversioned_fallback"] is False
    assert result["task_events"]["excluded_previous_release"] == 1
    assert result["voice_events"]["counted_physical"] == 0
    assert result["voice_events"]["legacy_unversioned_counted"] == 0
    assert result["voice_events"]["using_legacy_unversioned_fallback"] is False


def test_audit_prefers_explicit_current_release_over_legacy_unversioned(monkeypatch):
    monkeypatch.setattr(qea.quality_metrics, "events", lambda limit=1000: [
        {
            "kind": "task_turn",
            "release_version": None,
            "field_evidence": True,
            "client_mode": "fast",
            "route": "tool_loop",
            "intent": "old_unversioned",
            "metrics": {"total_elapsed_ms": 9000},
        },
        {
            "kind": "task_turn",
            "release_version": qea.quality_metrics.RELEASE_VERSION,
            "field_evidence": True,
            "client_mode": "fast",
            "route": "direct_local",
            "intent": "current",
            "metrics": {"total_elapsed_ms": 100},
        },
    ])
    monkeypatch.setattr(qea.latency_metrics, "events", lambda limit=500: [
        {"kind": "recognition", "release_version": None,
         "capture_mode": "physical_mic", "metrics": {"speech_end_to_text_ms": 9000}},
        {"kind": "recognition", "release_version": qea.quality_metrics.RELEASE_VERSION,
         "capture_mode": "physical_mic", "metrics": {"speech_end_to_text_ms": 100}},
    ])

    result = qea.audit()

    assert result["task_events"]["counted"] == 1
    assert result["task_events"]["counted_intents"] == [{"intent": "current", "count": 1}]
    assert result["task_events"]["legacy_unversioned_counted"] == 0
    assert result["task_events"]["using_legacy_unversioned_fallback"] is False
    assert result["task_events"]["excluded_previous_release"] == 1
    assert result["voice_events"]["counted_physical"] == 1
    assert result["voice_events"]["legacy_unversioned_counted"] == 0
    assert result["voice_events"]["using_legacy_unversioned_fallback"] is False
    assert result["voice_events"]["excluded_previous_release"] == 1
