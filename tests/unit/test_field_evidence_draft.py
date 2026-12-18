from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

PATH = SCRIPTS / "field_evidence_draft.py"
SPEC = importlib.util.spec_from_file_location("field_evidence_draft", PATH)
draft_mod = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(draft_mod)


def _seed_installer(root: Path) -> None:
    installer = root / "dist" / "XiaoyanAI-Setup.exe"
    installer.parent.mkdir(parents=True, exist_ok=True)
    installer.write_bytes(b"installer")


def test_build_draft_is_release_bound_and_privacy_safe(monkeypatch, tmp_path):
    _seed_installer(tmp_path)
    monkeypatch.setattr(draft_mod.quality_metrics, "scorecard", lambda: {
        "target_score": 90,
        "measured_score": None,
        "evidence_ready": False,
        "release_gate_passed": False,
        "missing_evidence": ["voice_recognitions"],
        "sample_progress": {"voice_recognitions": 2},
        "task_quality": {
            "task_success_rate": 0.9,
            "verified_action_rate": 0.95,
            "top_errors": [{"error_type": "fetch_failed", "count": 1}],
        },
    })
    monkeypatch.setattr(draft_mod.latency_metrics, "summary", lambda: {
        "recognition_count": 2,
        "recognition_failure_rate": 0.5,
        "ambient_ignored_count": 3,
        "metrics": {"speech_end_to_text_ms": {"samples": 2, "p95_ms": 800}},
    })
    monkeypatch.setattr(draft_mod.latency_metrics, "response_summary", lambda: {
        "response_count": 0,
        "success_count": 0,
        "failure_count": 0,
        "metrics": {},
        "reasons": [],
        "capture_modes": [],
    })

    payload = draft_mod.build_draft(
        "physical_microphone_stt_tts",
        root=tmp_path,
        note=r"user@example.com C:\Users\Tester https://x.test/a?token=abc",
    )

    encoded = json.dumps(payload, ensure_ascii=False)
    assert payload["release_version"] == draft_mod.RELEASE_VERSION
    assert payload["installer"]["present"] is True
    assert len(payload["installer"]["sha256"]) == 64
    assert payload["voice"]["recognition_count"] == 2
    assert "user@example.com" not in encoded
    assert r"C:\Users\Tester" not in encoded
    assert "token=abc" not in encoded
    assert payload["privacy"] == "summary_only_no_messages_audio_urls_accounts_paths_or_payloads"


def test_skill_marketplace_draft_includes_cross_user_summary(monkeypatch, tmp_path):
    _seed_installer(tmp_path)
    report = {
        "cross_user_verified": True,
        "read_only": {"api_ok": True, "skill_count": 1},
        "publish_test_skill": {
            "ok": True,
            "checks": [{"name": "download_zip_installable", "ok": True, "status": 200}],
        },
    }
    report_path = tmp_path / "reports" / "skill-marketplace-live-smoke.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr(draft_mod.quality_metrics, "scorecard", lambda: {})
    monkeypatch.setattr(draft_mod.latency_metrics, "summary", lambda: {})
    monkeypatch.setattr(draft_mod.latency_metrics, "response_summary", lambda: {})

    payload = draft_mod.build_draft("skill_marketplace_cross_user", root=tmp_path)

    assert payload["skill_marketplace"]["cross_user_verified"] is False
    assert payload["skill_marketplace"]["observed_cross_user_verified"] is True
    assert payload["skill_marketplace"]["evidence_validation"]["evidence_kind"] == "diagnostic"
    assert payload["skill_marketplace"]["checks"][0]["name"] == "download_zip_installable"
    assert payload["skill_marketplace"]["privacy"].startswith("no_passwords")


def test_write_draft_rejects_sensitive_payload_after_serialization(monkeypatch, tmp_path):
    _seed_installer(tmp_path)
    monkeypatch.setattr(draft_mod.quality_metrics, "scorecard", lambda: {
        "task_quality": {
            "top_errors": [{"error_type": "https://example.com/reset?token=abc", "count": 1}],
        },
    })
    monkeypatch.setattr(draft_mod.latency_metrics, "summary", lambda: {})
    monkeypatch.setattr(draft_mod.latency_metrics, "response_summary", lambda: {})

    # The top error is sanitized before serialization, so this should write.
    result = draft_mod.write_draft("slow_unstable_network", root=tmp_path)

    text = Path(result["path"]).read_text(encoding="utf-8")
    assert "token=abc" not in text
    assert "<redacted>" in text
