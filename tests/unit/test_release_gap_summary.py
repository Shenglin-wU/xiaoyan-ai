from __future__ import annotations

import importlib.util
import datetime as dt
import json
import sys
from pathlib import Path


_PATH = Path(__file__).resolve().parents[2] / "scripts" / "release_gap_summary.py"
_SPEC = importlib.util.spec_from_file_location("release_gap_summary", _PATH)
summary_mod = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(summary_mod)


def _write(root: Path, name: str, value: dict) -> None:
    path = root / "reports" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_gap_summary_reports_soak_quality_and_field_gaps(tmp_path):
    _write(tmp_path, "formal-release-gate.json", {
        "target_score": 90,
        "evidence_score": 40,
        "release_gate_passed": False,
        "missing_required_gates": [
            "live_task_and_voice_quality",
            "eight_hour_soak",
            "physical_field_matrix",
        ],
        "quality_scorecard": {
            "sample_requirements": {
                "task_turns": 30,
                "voice_recognitions": 20,
            },
            "sample_progress": {
                "task_turns": 12,
                "voice_recognitions": 0,
            },
            "task_quality": {
                "using_legacy_unversioned_fallback": True,
                "legacy_unversioned_events": 12,
                "timings": {"total_elapsed_ms": {"samples": 12, "p95_ms": 9000}},
            },
            "voice_quality": {
                "using_legacy_unversioned_fallback": True,
                "legacy_unversioned_events": 3,
                "event_count": 27,
                "recognition_count": 3,
                "ambient_ignored_count": 24,
                "recognition_failures": 1,
                "metrics": {},
            },
        },
        "field_checks": [
            {"name": "windows_10_clean_install", "passed": False,
             "validation": "record_missing"},
            {"name": "windows_11_clean_install", "passed": True,
             "validation": "verified"},
        ],
        "local_operation_field": {
            "passed": False,
            "validation": "local_operation_field_not_ready",
            "blockers": ["local_operation_field_session_not_product_http"],
        },
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "standby-soak-live-current.json", {
        "running": True,
        "started_at": "2026-07-16T10:00:00",
        "samples": [
            {"at": "2026-07-16T10:30:00", "service_state": "ready",
             "keepalive_running": True, "tts_available": True,
             "supervisor_restart_count": 0},
        ],
        "failures": [],
    })
    _write(tmp_path, "xiaoyan_diagnostic_bundle_20260717_120000.json", {
        "tts": {
            "available": True,
            "selected": "melotts",
            "output_enabled": True,
        }
    })

    report = summary_mod.build_summary(tmp_path)

    assert report["release_gate_passed"] is False
    assert report["installer_integrity"] == {"passed": True, "validation": "verified"}
    assert report["quality_sample_gaps"]["task_turns"]["missing"] == 18
    assert report["quality_sample_gaps"]["voice_recognitions"]["missing"] == 20
    assert report["quality_diagnostics"]["task_using_legacy_unversioned_fallback"] is True
    assert report["quality_diagnostics"]["task_total_p95_ms"] == 9000
    assert report["quality_diagnostics"]["voice_physical_event_count"] == 27
    assert report["quality_diagnostics"]["voice_recognition_count"] == 3
    assert report["quality_diagnostics"]["voice_ambient_ignored_count"] == 24
    assert report["quality_diagnostics"]["tts_start_latency_samples"] == 0
    assert report["voice_runtime_diagnostics"]["physical_mic_event_count"] == 27
    assert report["voice_runtime_diagnostics"]["formal_recognition_count"] == 3
    assert report["voice_runtime_diagnostics"]["ambient_ignored_count"] == 24
    assert report["voice_runtime_diagnostics"]["tts_available"] is True
    assert report["voice_runtime_diagnostics"]["tts_selected"] == "melotts"
    assert report["voice_runtime_diagnostics"]["voice_output_enabled"] is True
    assert report["voice_runtime_diagnostics"]["diagnostic_hint"] == (
        "tts_engine_available_but_no_physical_reply_start_evidence"
    )
    assert report["local_operation_field"]["validation"] == "local_operation_field_not_ready"
    assert report["live_soak"]["running"] is True
    assert report["live_soak"]["elapsed_s"] == 1800
    assert report["live_soak"]["target_duration_s"] == 28800.0
    assert report["live_soak"]["remaining_s_for_8h"] == 27000
    assert report["live_soak"]["stale"] is True
    assert report["live_soak"]["healthy_now"] is False
    assert report["missing_field_checks"][0]["check_id"] == "windows_10_clean_install"
    assert report["missing_field_checks"][0]["label_zh"] == "Windows 10 乾淨電腦安裝，一般使用者權限"
    assert len(report["next_actions"]) == 6
    assert "auto_promote_standby_soak.py --once" in report["next_actions"][0]
    assert "新版任務樣本" in " ".join(report["next_actions"])
    assert "TTS 開始延遲樣本" in " ".join(report["next_actions"])
    assert "local_operation_field_session.py --operator-confirm" in " ".join(report["next_actions"])


def test_gap_summary_marks_fresh_soak_healthy(tmp_path):
    now = dt.datetime.now()
    started = now - dt.timedelta(minutes=10)
    _write(tmp_path, "formal-release-gate.json", {
        "target_score": 90,
        "evidence_score": 40,
        "release_gate_passed": False,
        "missing_required_gates": ["eight_hour_soak"],
        "quality_scorecard": {"sample_requirements": {}, "sample_progress": {}},
        "field_checks": [],
    })
    _write(tmp_path, "standby-soak-live-current.json", {
        "running": True,
        "started_at": started.isoformat(timespec="seconds"),
        "samples": [
            {"at": now.isoformat(timespec="seconds"), "service_state": "ready",
             "keepalive_running": True, "tts_available": True,
             "supervisor_restart_count": 0},
        ],
        "failures": [],
        "resource_summary": {
            "sample_count": 20,
            "process_private_mb": {"first": 100.0, "last": 101.0, "growth": 1.0},
        },
    })

    report = summary_mod.build_summary(tmp_path)

    assert report["live_soak"]["stale"] is False
    assert report["live_soak"]["healthy_now"] is True
    assert report["live_soak"]["resource_healthy_now"] is True
    assert report["live_soak"]["resource_summary"]["process_private_mb"]["growth"] == 1.0
    projection = report["live_soak"]["resource_projection"]
    assert projection["available"] is True
    assert projection["target_duration_s"] == 28800.0
    assert projection["metrics"]["process_private_mb"]["growth"] == 1.0
    assert projection["metrics"]["process_private_mb"]["growth_per_hour"] >= 0


def test_gap_summary_surfaces_soak_resource_growth_failure(tmp_path):
    now = dt.datetime.now()
    started = now - dt.timedelta(minutes=30)
    _write(tmp_path, "formal-release-gate.json", {
        "target_score": 90,
        "evidence_score": 40,
        "release_gate_passed": False,
        "missing_required_gates": ["eight_hour_soak"],
        "quality_scorecard": {"sample_requirements": {}, "sample_progress": {}},
        "field_checks": [],
    })
    _write(tmp_path, "standby-soak-live-current.json", {
        "running": True,
        "started_at": started.isoformat(timespec="seconds"),
        "samples": [
            {"at": now.isoformat(timespec="seconds"), "service_state": "ready",
             "keepalive_running": True, "tts_available": True,
             "supervisor_restart_count": 0},
        ],
        "failures": [{"at": now.isoformat(timespec="seconds"), "reason": "process_memory_growth"}],
        "resource_summary": {
            "sample_count": 30,
            "process_private_mb": {"first": 100.0, "last": 420.0, "growth": 320.0},
        },
    })

    report = summary_mod.build_summary(tmp_path)

    assert report["live_soak"]["healthy_now"] is False
    assert report["live_soak"]["resource_healthy_now"] is False
    assert report["live_soak"]["resource_failure_reasons"] == ["process_memory_growth"]


def test_gap_summary_gives_specific_line_visible_action_when_line_tasks_missing(tmp_path):
    _write(tmp_path, "formal-release-gate.json", {
        "target_score": 90,
        "evidence_score": 40,
        "release_gate_passed": False,
        "missing_required_gates": ["local_operation_field"],
        "quality_scorecard": {"sample_requirements": {}, "sample_progress": {}},
        "field_checks": [],
        "local_operation_field": {
            "passed": False,
            "validation": "local_operation_field_not_ready",
            "blockers": [
                "required_local_task_not_passed:task-34",
                "required_local_task_not_passed:task-35",
            ],
            "warnings": ["line_send_not_tested_optional_high_risk"],
        },
    })

    report = summary_mod.build_summary(tmp_path)
    actions = "\n".join(report["next_actions"])

    assert "一次性 LINE 測試聊天室" in actions
    assert "--i-understand-line-visible --task-id task-34 --task-id task-35" in actions
    assert "--include-send --i-understand-line-send" in actions


def test_gap_summary_prefers_fresh_8h_soak_over_stale_live_current(tmp_path):
    now = dt.datetime.now().replace(microsecond=0)
    stale = now - dt.timedelta(hours=2)
    _write(tmp_path, "formal-release-gate.json", {
        "target_score": 90,
        "evidence_score": 40,
        "release_gate_passed": False,
        "missing_required_gates": ["eight_hour_soak"],
        "quality_scorecard": {"sample_requirements": {}, "sample_progress": {}},
        "field_checks": [],
    })
    _write(tmp_path, "standby-soak-live-current.json", {
        "running": True,
        "started_at": (stale - dt.timedelta(hours=1)).isoformat(timespec="seconds"),
        "samples": [
            {"at": stale.isoformat(timespec="seconds"), "service_state": "ready",
             "keepalive_running": True, "tts_available": True,
             "supervisor_restart_count": 0},
        ],
        "failures": [],
    })
    _write(tmp_path, "standby-soak-8h.json", {
        "running": True,
        "started_at": (now - dt.timedelta(minutes=10)).isoformat(timespec="seconds"),
        "samples": [
            {"at": now.isoformat(timespec="seconds"), "service_state": "ready",
             "keepalive_running": True, "tts_available": True,
             "supervisor_restart_count": 0},
        ],
        "failures": [],
    })

    report = summary_mod.build_summary(tmp_path)

    assert report["live_soak"]["last_sample_at"] == now.isoformat(timespec="seconds")
    assert report["live_soak"]["stale"] is False
    assert report["live_soak"]["healthy_now"] is True


def test_gap_summary_treats_busy_soak_as_healthy_progress(tmp_path):
    now = dt.datetime.now()
    started = now - dt.timedelta(minutes=10)
    _write(tmp_path, "formal-release-gate.json", {
        "target_score": 90,
        "evidence_score": 40,
        "release_gate_passed": False,
        "missing_required_gates": ["eight_hour_soak"],
        "quality_scorecard": {"sample_requirements": {}, "sample_progress": {}},
        "field_checks": [],
    })
    _write(tmp_path, "standby-soak-live-current.json", {
        "running": True,
        "started_at": started.isoformat(timespec="seconds"),
        "samples": [
            {"at": now.isoformat(timespec="seconds"), "service_state": "busy",
             "keepalive_running": True, "tts_available": True,
             "supervisor_restart_count": 0},
        ],
        "failures": [],
    })

    report = summary_mod.build_summary(tmp_path)

    assert report["live_soak"]["last_state"] == "busy"
    assert report["live_soak"]["healthy_now"] is True


def test_gap_summary_has_publish_action_when_no_gaps(tmp_path):
    _write(tmp_path, "formal-release-gate.json", {
        "target_score": 90,
        "evidence_score": 100,
        "release_gate_passed": True,
        "missing_required_gates": [],
        "quality_scorecard": {
            "sample_requirements": {"task_turns": 30},
            "sample_progress": {"task_turns": 30},
        },
        "field_checks": [
            {"name": "windows_10_clean_install", "passed": True,
             "validation": "verified"},
        ],
        "local_operation_field": {
            "passed": True,
            "validation": "verified",
        },
    })

    report = summary_mod.build_summary(tmp_path)

    assert report["quality_sample_gaps"] == {}
    assert report["missing_field_checks"] == []
    assert report["next_actions"] == [
        "所有正式證據類別都已具備；發布前請重跑 formal_release_gate.py --enforce。"
    ]


def test_gap_summary_refreshes_stale_formal_installer_sha(tmp_path, monkeypatch):
    _write(tmp_path, "formal-release-gate.json", {
        "target_score": 90,
        "evidence_score": 20,
        "release_gate_passed": False,
        "missing_required_gates": ["package_and_architecture"],
        "installer_integrity": {
            "passed": False,
            "installer_sha256": "old-sha",
            "validation": "installer_sha_mismatch",
        },
        "quality_scorecard": {"sample_requirements": {}, "sample_progress": {}},
        "field_checks": [],
    })
    (tmp_path / "dist").mkdir(parents=True)
    (tmp_path / "dist" / "installer-report.json").write_text(
        json.dumps({"sha256": "new-sha"}), encoding="utf-8"
    )

    monkeypatch.setattr(summary_mod.formal_release_gate, "evaluate", lambda root: {
        "target_score": 90,
        "evidence_score": 40,
        "release_gate_passed": False,
        "missing_required_gates": ["eight_hour_soak"],
        "installer_integrity": {
            "passed": True,
            "installer_sha256": "new-sha",
            "validation": "verified",
        },
        "quality_scorecard": {"sample_requirements": {}, "sample_progress": {}},
        "field_checks": [],
    })

    report = summary_mod.build_summary(tmp_path)

    assert report["installer_integrity"]["installer_sha256"] == "new-sha"
    assert report["installer_integrity"]["validation"] == "verified"
    assert report["missing_required_gates"] == ["eight_hour_soak"]


def test_gap_summary_refreshes_formal_report_when_required_gate_schema_changes(tmp_path, monkeypatch):
    _write(tmp_path, "formal-release-gate.json", {
        "target_score": 90,
        "evidence_score": 40,
        "release_gate_passed": False,
        "missing_required_gates": ["eight_hour_soak"],
        "required_gates": {
            "package_and_architecture": True,
            "eight_hour_soak": False,
        },
        "installer_integrity": {
            "passed": True,
            "installer_sha256": "same-sha",
            "validation": "verified",
        },
        "quality_scorecard": {"sample_requirements": {}, "sample_progress": {}},
        "field_checks": [],
    })
    (tmp_path / "dist").mkdir(parents=True)
    (tmp_path / "dist" / "installer-report.json").write_text(
        json.dumps({"sha256": "same-sha"}), encoding="utf-8"
    )

    monkeypatch.setattr(summary_mod.formal_release_gate, "evaluate", lambda root: {
        "target_score": 90,
        "evidence_score": 35,
        "release_gate_passed": False,
        "missing_required_gates": ["official_site_update", "skill_marketplace_cross_user"],
        "required_gates": {
            "package_and_architecture": True,
            "official_site_update": False,
            "skill_marketplace_cross_user": False,
        },
        "installer_integrity": {
            "passed": True,
            "installer_sha256": "same-sha",
            "validation": "verified",
        },
        "quality_scorecard": {"sample_requirements": {}, "sample_progress": {}},
        "field_checks": [],
    })

    report = summary_mod.build_summary(tmp_path)

    assert report["evidence_score"] == 35
    assert report["missing_required_gates"] == [
        "official_site_update", "skill_marketplace_cross_user"]


def test_main_writes_default_report_file(tmp_path, monkeypatch, capsys):
    _write(tmp_path, "formal-release-gate.json", {
        "target_score": 90,
        "evidence_score": 40,
        "release_gate_passed": False,
        "missing_required_gates": ["eight_hour_soak"],
        "quality_scorecard": {"sample_requirements": {}, "sample_progress": {}},
        "field_checks": [],
    })
    _write(tmp_path, "standby-soak-live-current.json", {
        "running": True,
        "started_at": "2026-07-16T10:00:00",
        "samples": [],
        "failures": [],
    })
    monkeypatch.setattr(summary_mod, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["release_gap_summary.py"])

    assert summary_mod.main() == 0

    written = json.loads((tmp_path / "reports" / "release-gap-summary.json").read_text(encoding="utf-8"))
    assert written["evidence_score"] == 40
    assert written["missing_required_gates"] == ["eight_hour_soak"]
    assert "release_gate_passed" in capsys.readouterr().out
