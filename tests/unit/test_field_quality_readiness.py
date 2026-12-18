from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


_PATH = Path(__file__).resolve().parents[2] / "scripts" / "field_quality_readiness.py"
_SPEC = importlib.util.spec_from_file_location("field_quality_readiness", _PATH)
readiness_mod = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(readiness_mod)


def test_readiness_reports_missing_samples():
    report = readiness_mod.readiness(scorecard={
        "target_score": 90,
        "measured_score": None,
        "evidence_ready": False,
        "release_gate_passed": False,
        "sample_requirements": {
            "task_turns": 30,
            "distinct_intents": 5,
            "voice_recognitions": 20,
        },
        "sample_progress": {
            "task_turns": 12,
            "distinct_intents": 3,
            "voice_recognitions": 0,
        },
        "voice_quality": {
            "event_count": 27,
            "recognition_count": 2,
            "ambient_ignored_count": 25,
            "recognition_failures": 1,
            "metrics": {"response_to_tts_ms": {"samples": 0}},
        },
        "gates": [
            {"name": "task_success_rate", "value": None,
             "target": 0.9, "direction": "gte",
             "evidence_ready": False, "passed": None},
        ],
    }, voice_preflight={
        "passed": False,
        "blockers": ["physical_mic_recognition_samples_missing"],
        "warnings": ["recognition_failure_rate_high"],
        "recognition": {"count": 0, "required": 20},
        "tts": {"physical_start_samples": 0, "required": 10},
        "next_actions": ["請用實體麥克風再收集 20 筆語音辨識樣本。"],
        "privacy": "counts_timings_modes_and_reason_codes_only_no_audio_no_transcripts_no_accounts_no_paths",
    })

    gaps = {row["name"]: row for row in report["missing_samples"]}
    assert report["release_gate_passed"] is False
    assert gaps["task_turns"]["missing"] == 18
    assert gaps["distinct_intents"]["missing"] == 2
    assert gaps["voice_recognitions"]["missing"] == 20
    assert report["gate_checks"][0]["name"] == "task_success_rate"
    assert report["voice_evidence_preflight"]["passed"] is False
    assert "physical_mic_recognition_samples_missing" in report["voice_evidence_preflight"]["blockers"]
    assert report["voice_diagnostics"]["physical_mic_event_count"] == 27
    assert report["voice_diagnostics"]["formal_recognition_count"] == 2
    assert report["voice_diagnostics"]["ambient_ignored_count"] == 25


def test_readiness_passes_when_scorecard_passes():
    requirements = {
        "task_turns": 30,
        "distinct_intents": 5,
        "distinct_routes": 3,
        "task_total_latency_samples": 24,
        "executed_tool_actions": 10,
        "voice_recognitions": 20,
        "voice_stt_latency_samples": 20,
        "tts_start_latency_samples": 10,
    }
    report = readiness_mod.readiness(scorecard={
        "target_score": 90,
        "measured_score": 100,
        "evidence_ready": True,
        "release_gate_passed": True,
        "sample_requirements": requirements,
        "sample_progress": requirements,
        "gates": [
            {"name": "task_success_rate", "value": 1.0,
             "target": 0.9, "direction": "gte",
             "evidence_ready": True, "passed": True},
        ],
    }, voice_preflight={
        "passed": True,
        "blockers": [],
        "warnings": [],
        "recognition": {"count": 20, "required": 20},
        "tts": {"physical_start_samples": 10, "required": 10},
        "next_actions": ["語音證據已足夠，請重跑 formal_release_gate.py。"],
        "privacy": "counts_timings_modes_and_reason_codes_only_no_audio_no_transcripts_no_accounts_no_paths",
    })

    assert report["release_gate_passed"] is True
    assert report["missing_samples"] == []
    assert all(row["passed"] for row in report["sample_checks"])
    assert report["voice_evidence_preflight"]["passed"] is True


def test_main_writes_default_report_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(readiness_mod, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["field_quality_readiness.py"])
    monkeypatch.setattr(readiness_mod, "readiness", lambda: {
        "schema_version": 1,
        "target_score": 90,
        "measured_score": None,
        "evidence_ready": False,
        "release_gate_passed": False,
        "sample_checks": [],
        "gate_checks": [],
        "missing_samples": [{"name": "task_turns", "have": 0, "need": 30, "missing": 30}],
        "privacy": "summary_only_no_messages_audio_urls_accounts_or_paths",
    })

    assert readiness_mod.main() == 1

    written = json.loads((tmp_path / "reports" / "field-quality-readiness.json").read_text())
    assert written["release_gate_passed"] is False
    assert written["missing_samples"][0]["name"] == "task_turns"
    assert "field_quality_readiness" not in capsys.readouterr().err


def test_main_report_only_returns_success_for_incomplete_report(tmp_path, monkeypatch):
    monkeypatch.setattr(readiness_mod, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["field_quality_readiness.py", "--report-only"])
    monkeypatch.setattr(readiness_mod, "readiness", lambda: {
        "schema_version": 1,
        "target_score": 90,
        "measured_score": None,
        "evidence_ready": False,
        "release_gate_passed": False,
        "sample_checks": [],
        "gate_checks": [],
        "missing_samples": [{"name": "voice_recognitions", "have": 2, "need": 20, "missing": 18}],
        "privacy": "summary_only_no_messages_audio_urls_accounts_or_paths",
    })

    assert readiness_mod.main() == 0

    written = json.loads((tmp_path / "reports" / "field-quality-readiness.json").read_text())
    assert written["release_gate_passed"] is False
    assert written["missing_samples"][0]["name"] == "voice_recognitions"
