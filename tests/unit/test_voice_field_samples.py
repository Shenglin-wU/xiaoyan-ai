from __future__ import annotations

import json

import pytest


def test_voice_field_sample_requires_physical_mic_confirmation(monkeypatch, tmp_path):
    from app import paths
    from app.runtime import voice_field_samples
    from app.voice import latency_metrics

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)

    with pytest.raises(ValueError, match="physical_mic_confirmation_required"):
        voice_field_samples.record_physical_voice_sample(
            recognition_success=True,
            speech_end_to_text_ms=900,
        )

    assert latency_metrics.events() == []


def test_voice_field_sample_records_formal_recognition_and_tts_without_content(monkeypatch, tmp_path):
    from app import paths
    from app.runtime import voice_field_samples
    from app.voice import latency_metrics

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)

    result = voice_field_samples.record_physical_voice_sample(
        recognition_success=True,
        speech_end_to_text_ms=1100,
        text_to_response_ms=300,
        response_to_tts_ms=420,
        confirm_physical_mic=True,
    )

    voice_summary = latency_metrics.summary()
    response_summary = latency_metrics.response_summary()

    assert result["recorded"] is True
    assert result["capture_mode"] == "physical_mic"
    assert voice_summary["recognition_count"] == 1
    assert voice_summary["metrics"]["speech_end_to_text_ms"]["p95_ms"] == 1100.0
    assert response_summary["physical_tts_start_samples"] == 1
    assert response_summary["metrics"]["response_to_tts_ms"]["p95_ms"] == 420.0
    dumped = (tmp_path / "voice_latency.jsonl").read_text(encoding="utf-8")
    assert "transcript" not in dumped
    assert "audio" not in dumped
    assert "user@example.com" not in dumped


def test_record_voice_field_sample_cli_refreshes_reports(monkeypatch, tmp_path, capsys):
    from app import paths
    from scripts import record_voice_field_sample as cli

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path)
    refreshed = {"called": False}

    def fake_refresh():
        refreshed["called"] = True
        return {"voice_evidence_preflight": True}

    monkeypatch.setattr(cli, "_refresh_reports", fake_refresh)

    rc = cli.main([
        "--confirm-physical-mic",
        "--recognized",
        "pass",
        "--speech-end-to-text-ms",
        "900",
        "--response-to-tts-ms",
        "350",
        "--refresh-reports",
    ])

    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert refreshed["called"] is True
    assert payload["recorded"] is True
    assert payload["refreshed_reports"] == {"voice_evidence_preflight": True}
