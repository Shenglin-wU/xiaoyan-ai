from __future__ import annotations

import json


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def test_release_status_summary_is_privacy_safe_and_actionable(tmp_path):
    from app.runtime import release_status

    _write(tmp_path / "formal-release-gate.json", {
        "release_gate_passed": False,
        "target_score": 90,
        "evidence_score": 71.11,
        "missing_required_gates": ["live_task_and_voice_quality", "physical_field_matrix"],
        "required_gates": {"official_site_update": True, "live_task_and_voice_quality": False},
        "points": {"official_site_update": 10.0, "live_task_and_voice_quality": 0.0},
    })
    _write(tmp_path / "voice-evidence-preflight.json", {
        "passed": False,
        "blockers": ["physical_mic_recognition_samples_missing"],
        "warnings": ["no_physical_mic_reply_rows"],
        "next_actions": ["Collect real microphone samples."],
        "recognition": {"count": 2, "required": 20, "failure_rate": 0.5},
        "tts": {"physical_start_samples": 0, "required": 10, "physical_response_count": 0},
    })
    _write(tmp_path / "field-acceptance-status.json", {
        "installer_present": True,
        "installer_sha256": "a" * 64,
        "passed_count": 1,
        "total_count": 9,
        "missing_count": 8,
        "all_passed": False,
        "missing_checks": [
            {"check_id": "windows_10_clean_install", "label": "Windows 10", "passed": False,
             "validation": "record_missing", "record_count": 0}
        ],
    })
    _write(tmp_path / "beta-online-readiness.json", {
        "beta_ready": True,
        "production_ready": False,
        "allowed_scope": "limited_beta_testers_only",
        "not_production_reasons": ["physical_field_matrix"],
    })

    out = release_status.summary(reports_dir=tmp_path)
    dumped = json.dumps(out, ensure_ascii=False).lower()

    assert out["formal"]["release_gate_passed"] is False
    assert out["beta"]["beta_ready"] is True
    assert out["voice"]["recognition"]["count"] == 2
    assert out["field_acceptance"]["missing_checks"][0]["check_id"] == "windows_10_clean_install"
    assert any("microphone" in item for item in out["next_actions"])
    assert "super-secret-password" not in dumped
    assert "raw-token" not in dumped
    assert "user@example.com" not in dumped


def test_runtime_release_status_endpoint(monkeypatch):
    from app.api import runtime

    monkeypatch.setattr("app.runtime.release_status.summary",
                        lambda: {"release_version": "0.0.1", "formal": {"release_gate_passed": False}})

    out = runtime.runtime_release_status()

    assert out["ok"] is True
    assert out["release_status"]["release_version"] == "0.0.1"
    assert out["release_status"]["formal"]["release_gate_passed"] is False
