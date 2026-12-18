from __future__ import annotations

import importlib.util
import json
import sys
import datetime as dt
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

_PATH = SCRIPTS / "release_dashboard.py"
_SPEC = importlib.util.spec_from_file_location("release_dashboard", _PATH)
dashboard_mod = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(dashboard_mod)


def _write(root: Path, rel: str, value: dict) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_dashboard_invokes_safe_operator_report_refresh(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        dashboard_mod,
        "_refresh_safe_operator_reports",
        lambda root: calls.append(root),
    )
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["live_task_and_voice_quality"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "voice_recognitions"}],
        "voice_diagnostics": {
            "physical_mic_event_count": 27,
            "formal_recognition_count": 2,
            "ambient_ignored_count": 25,
            "formal_tts_start_samples": 0,
        },
    })

    dashboard_mod.dashboard(tmp_path)

    assert calls == [tmp_path]


def test_dashboard_reports_waiting_for_healthy_soak(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": [
            "live_task_and_voice_quality",
            "eight_hour_soak",
            "physical_field_matrix",
        ],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/release-gap-summary.json", {
        "live_soak": {
            "running": True,
            "healthy_now": True,
            "remaining_s_for_8h": 20000,
            "sample_count": 100,
            "failure_count": 0,
            "resource_healthy_now": True,
            "resource_summary": {
                "sample_count": 100,
                "process_private_mb": {"first": 100.0, "last": 102.0, "growth": 2.0},
            },
        },
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "task_turns"}],
    })
    _write(tmp_path, "reports/field-acceptance-status.json", {
        "all_passed": False,
        "passed_count": 0,
        "total_count": 8,
        "missing_checks": [{
            "check_id": "windows_10_clean_install",
            "record_command": "record windows 10",
        }],
    })
    _write(tmp_path, "dist/installer-report.json", {
        "sha256": "installer-a",
        "version": "0.0.62",
        "signing": {"signed": False},
    })
    _write(tmp_path, "dist/release-report.json", {"sha256": "zip-a"})
    _write(tmp_path, "reports/field-acceptance-packet.json", {
        "artifacts": {"installer_sha256": "installer-a", "clean_zip_sha256": "zip-a"},
    })

    report = dashboard_mod.dashboard(tmp_path)

    assert report["stage"] == "waiting_for_8h_soak"
    assert report["live_soak"]["healthy_now"] is True
    assert report["live_soak"]["target_duration_s"] == 28800.0
    assert report["live_soak"]["resource_healthy_now"] is True
    assert report["live_soak"]["resource_summary"]["process_private_mb"]["growth"] == 2.0
    assert report["live_soak"]["resource_projection"] == {}
    assert report["field_acceptance"]["packet"]["current"] is True
    assert any("距離 8 小時還剩 20000 秒" in item for item in report["next_actions"])
    assert any("formal_release_gate.py" in item for item in report["next_actions"])
    assert not any("auto_promote_standby_soak.py --once" in item for item in report["next_actions"])
    assert any("record windows 10" in item for item in report["next_actions"])
    assert not any("field_acceptance_packet.py" in item for item in report["next_actions"])
    assert any("field_quality_session.py" in item for item in report["next_actions"])


def test_dashboard_reports_auto_promote_watcher_for_running_soak(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["eight_hour_soak"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/release-gap-summary.json", {
        "live_soak": {
            "running": True,
            "healthy_now": True,
            "remaining_s_for_8h": 20000,
            "sample_count": 100,
            "failure_count": 0,
        },
    })
    _write(tmp_path, "reports/standby-soak-auto-promote.json", {
        "checked_at": "2026-07-17T20:13:30",
        "waiting": True,
        "source_selection": "latest_sample_at",
        "live_status": {
            "running": True,
            "sample_count": 100,
            "failure_count": 0,
        },
        "promotion": {"ok": False, "validation": "still_running"},
        "refresh_ok": None,
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": True,
        "missing_samples": [],
    })
    _write(tmp_path, "reports/field-acceptance-status.json", {
        "all_passed": True,
        "passed_count": 8,
        "total_count": 8,
        "missing_checks": [],
    })
    _write(tmp_path, "dist/installer-report.json", {
        "sha256": "installer-a",
        "version": "0.0.62",
        "signing": {"signed": False},
    })
    _write(tmp_path, "dist/release-report.json", {"sha256": "zip-a"})
    _write(tmp_path, "reports/field-acceptance-packet.json", {
        "artifacts": {"installer_sha256": "installer-a", "clean_zip_sha256": "zip-a"},
    })

    report = dashboard_mod.dashboard(tmp_path)

    assert report["stage"] == "waiting_for_8h_soak"
    assert report["standby_soak_auto_promote"]["present"] is True
    assert report["standby_soak_auto_promote"]["waiting"] is True
    assert report["standby_soak_auto_promote"]["live_status"]["sample_count"] == 100
    actions = "\n".join(report["next_actions"])
    assert "auto-promote watcher 正在等待待機測試完成" in actions
    assert "formal_release_gate.py" in actions
    assert "After it finishes, rerun" not in actions


def test_dashboard_reports_quality_session_guide_when_present(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["live_task_and_voice_quality"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "voice_recognitions"}],
        "voice_diagnostics": {
            "physical_mic_event_count": 27,
            "formal_recognition_count": 2,
            "ambient_ignored_count": 25,
            "formal_tts_start_samples": 0,
        },
    })
    _write(tmp_path, "reports/field-quality-session.json", {
        "quality_gate": {
            "missing_samples": [{"name": "voice_recognitions", "missing": 20}],
        },
        "next_task_prompts": [{"id": "task-01"}],
        "next_voice_prompts": [{"id": "voice-01"}, {"id": "voice-02"}],
        "privacy": "summary_only_no_messages_audio_urls_accounts_paths",
    })
    _write(tmp_path, "reports/release-gap-summary.json", {
        "voice_runtime_diagnostics": {
            "tts_available": True,
            "tts_selected": "melotts",
            "voice_output_enabled": True,
            "tts_start_latency_samples": 0,
            "missing_physical_tts_start_samples": True,
            "diagnostic_hint": "tts_engine_available_but_no_physical_reply_start_evidence",
            "privacy": "provider_and_counts_only_no_text_no_audio",
        },
    })
    _write(tmp_path, "reports/quality-evidence-audit.json", {
        "voice_events": {
            "physical_response_count": 0,
            "tts_response_diagnostic": {
                "response_count": 0,
                "privacy": "timings_and_reason_codes_only_no_text_or_audio",
            },
        },
        "privacy": "counts_only_no_messages_audio_urls_accounts_paths_or_payloads",
    })

    report = dashboard_mod.dashboard(tmp_path)

    guide = report["quality"]["session_guide"]
    assert guide["present"] is True
    assert guide["missing_samples"] == [{"name": "voice_recognitions", "missing": 20}]
    assert guide["current_missing_samples"] == [{"name": "voice_recognitions"}]
    assert guide["obsolete_missing_samples"] == []
    assert guide["note"] == "missing_samples_filtered_by_latest_quality_readiness"
    assert guide["next_task_count"] == 1
    assert guide["next_voice_count"] == 2
    assert not any("field_quality_session.py" in item for item in report["next_actions"])
    assert report["quality"]["runtime_diagnostics"]["tts_selected"] == "melotts"
    assert report["quality"]["voice_diagnostics"]["physical_mic_event_count"] == 27
    assert report["quality"]["voice_diagnostics"]["formal_recognition_count"] == 2
    assert report["quality"]["voice_diagnostics"]["ambient_ignored_count"] == 25
    assert any("TTS 引擎可用" in item for item in report["next_actions"])
    assert any("voice_tts_self_test.py" in item for item in report["next_actions"])
    assert any("/api/voice/diagnostics" in item for item in report["next_actions"])


def test_dashboard_filters_stale_quality_session_missing_samples(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["live_task_and_voice_quality"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "voice_recognitions"}],
    })
    _write(tmp_path, "reports/field-quality-session.json", {
        "quality_gate": {
            "missing_samples": [
                {"name": "task_turns", "missing": 25},
                {"name": "voice_recognitions", "missing": 18},
            ],
        },
        "next_task_prompts": [{"id": "task-01"}],
        "next_voice_prompts": [{"id": "voice-01"}],
        "privacy": "summary_only_no_messages_audio_urls_accounts_paths",
    })

    report = dashboard_mod.dashboard(tmp_path)

    guide = report["quality"]["session_guide"]
    assert guide["missing_samples"] == [{"name": "voice_recognitions", "missing": 18}]
    assert guide["current_missing_samples"] == [{"name": "voice_recognitions"}]
    assert guide["obsolete_missing_samples"] == [{"name": "task_turns", "missing": 25}]


def test_dashboard_surfaces_successful_tts_self_test(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["live_task_and_voice_quality"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "tts_start_latency_samples"}],
    })
    _write(tmp_path, "reports/release-gap-summary.json", {
        "voice_runtime_diagnostics": {
            "tts_available": True,
            "tts_selected": "melotts",
            "voice_output_enabled": True,
            "diagnostic_hint": "tts_engine_available_but_no_physical_reply_start_evidence",
        },
    })
    _write(tmp_path, "reports/quality-evidence-audit.json", {
        "voice_events": {
            "physical_response_count": 0,
            "tts_response_diagnostic": {"response_count": 0},
        },
    })
    _write(tmp_path, "reports/voice-tts-self-test.json", {
        "ok": True,
        "status": 200,
        "reason": "started",
        "latency_ms": 321.0,
        "capture_mode": "desktop_tts_self_test",
        "formal_evidence": False,
        "checks": {"tts_started": True, "diagnostic_only": True},
        "privacy": "status_reason_latency_only_no_text_no_audio_no_account_no_path",
    })

    report = dashboard_mod.dashboard(tmp_path)

    self_test = report["voice_tts_self_test"]
    assert self_test["present"] is True
    assert self_test["ok"] is True
    assert self_test["formal_evidence"] is False
    assert any("桌面 TTS 自測可以開始朗讀" in item
               for item in report["next_actions"])


def test_dashboard_surfaces_operation_speed_report(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["live_task_and_voice_quality"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "voice_recognitions"}],
    })
    _write(tmp_path, "reports/operation-speed-report.json", {
        "task_samples": 86,
        "fast_route_coverage": 0.7791,
        "fast_route_latency": {"samples": 67, "p95_ms": 5266.0},
        "tool_loop_latency": {"samples": 19, "p95_ms": 67578.0},
        "critical_local_operations": {
            "required_groups": ["open_app", "line_read"],
            "covered_groups": ["open_app"],
            "missing_groups": ["line_read"],
            "slow_groups": [],
        },
        "slow_intents": [{"intent": "open_result", "count": 6, "p95_ms": 25655.0}],
        "next_actions": ["Convert recurring slow tool_loop intents into deterministic routes."],
        "privacy": "counts_and_timings_only_no_messages_urls_accounts_paths_or_payloads",
    })

    report = dashboard_mod.dashboard(tmp_path)

    speed = report["operation_speed"]
    assert speed["present"] is True
    assert speed["task_samples"] == 86
    assert speed["fast_route_coverage"] == 0.7791
    assert speed["tool_loop_latency"]["p95_ms"] == 67578.0
    assert speed["critical_local_operations"]["missing_groups"] == ["line_read"]
    assert speed["slow_intents"][0]["intent"] == "open_result"
    assert any("操作速度：" in item for item in report["next_actions"])


def test_dashboard_surfaces_voice_evidence_preflight(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["live_task_and_voice_quality"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "voice_recognitions"}],
    })
    _write(tmp_path, "reports/voice-evidence-preflight.json", {
        "passed": False,
        "blockers": [
            "physical_mic_recognition_samples_missing",
            "physical_mic_tts_start_samples_missing",
        ],
        "warnings": ["recognition_failure_rate_high"],
        "voice_reply_enabled": True,
        "runtime": {
            "mic_authorized": False,
            "standby_enabled": False,
            "continuous_enabled": True,
            "label": "麥克風已關閉",
        },
        "recognition": {
            "count": 2,
            "required": 20,
            "failure_rate": 0.5,
            "speech_end_to_text_p95_ms": 1585.0,
        },
        "tts": {
            "physical_start_samples": 0,
            "required": 10,
            "response_to_tts_p95_ms": None,
        },
        "next_actions": ["用原生對話球實體麥克風完成至少 18 句可辨識語音。"],
        "privacy": "counts_timings_modes_and_reason_codes_only_no_audio_no_transcripts_no_accounts_no_paths",
    })

    report = dashboard_mod.dashboard(tmp_path)

    voice = report["voice_evidence_preflight"]
    assert voice["present"] is True
    assert voice["passed"] is False
    assert "physical_mic_recognition_samples_missing" in voice["blockers"]
    assert voice["runtime"]["mic_authorized"] is False
    assert voice["runtime"]["standby_enabled"] is False
    assert voice["runtime"]["continuous_enabled"] is True
    assert voice["runtime"]["label"] == "麥克風已關閉"
    assert voice["recognition"]["count"] == 2
    assert voice["tts"]["physical_start_samples"] == 0
    sensitive_keys = {"transcript", "audio", "token", "email", "account"}
    assert not (sensitive_keys & set(voice.keys()))
    assert not (sensitive_keys & set(voice["runtime"].keys()))
    assert any("語音證據：" in item for item in report["next_actions"])


def test_dashboard_surfaces_goal_acceptance_matrix(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 56.11,
        "missing_required_gates": ["live_task_and_voice_quality"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "voice_recognitions"}],
    })
    _write(tmp_path, "reports/goal-acceptance-matrix.json", {
        "target": "taiwan_jarvis_90",
        "passed_count": 3,
        "total_count": 9,
        "completion_ratio": 0.3333,
        "all_passed": False,
        "items": [
            {
                "key": "realtime_voice",
                "label": "即時語音辨識、回覆與中斷",
                "passed": False,
                "validation": "missing_voice_evidence",
                "blockers": ["physical_mic_recognition_samples_missing"],
            }
        ],
        "blockers": ["realtime_voice:physical_mic_recognition_samples_missing"],
        "next_actions": ["collect voice evidence"],
        "privacy": "summary_only_no_messages_audio_urls_accounts_paths_or_payloads",
    })

    report = dashboard_mod.dashboard(tmp_path)

    matrix = report["goal_acceptance_matrix"]
    assert matrix["present"] is True
    assert matrix["target"] == "taiwan_jarvis_90"
    assert matrix["passed_count"] == 3
    assert matrix["total_count"] == 9
    assert matrix["items"][0]["key"] == "realtime_voice"
    assert "realtime_voice:physical_mic_recognition_samples_missing" in matrix["blockers"]


def test_dashboard_surfaces_local_operation_preflight(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["live_task_and_voice_quality"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "voice_recognitions"}],
    })
    _write(tmp_path, "reports/local-operation-preflight.json", {
        "passed": True,
        "case_count": 8,
        "passed_count": 8,
        "failed_cases": [],
        "coverage": {
            "open_folder": True,
            "open_file_manager": True,
            "open_path": True,
            "open_local_item": True,
            "open_line": True,
            "line_read": True,
            "line_reply_draft": True,
            "line_reply_send_confirmed": True,
        },
        "evidence_kind": "contract_preflight_not_physical_field_evidence",
        "next_actions": [
            "Local operation route contracts pass; collect real field speed samples through the desktop orb."
        ],
        "privacy": "route_reasons_tool_names_and_redacted_args_only_no_line_content_no_paths_no_accounts",
    })

    report = dashboard_mod.dashboard(tmp_path)

    local = report["local_operation_preflight"]
    assert local["present"] is True
    assert local["passed"] is True
    assert local["coverage"]["line_reply_send_confirmed"] is True
    assert local["evidence_kind"] == "contract_preflight_not_physical_field_evidence"
    assert any("本機操作合約 preflight 已通過" in item for item in report["next_actions"])


def test_dashboard_surfaces_local_operation_field_session(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["live_task_and_voice_quality"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "voice_recognitions"}],
    })
    _write(tmp_path, "reports/local-operation-field-session-run.json", {
        "mode": "product_http",
        "client_mode": "fast",
        "include_send": False,
        "selected_count": 5,
        "sent_count": 5,
        "results": [
            {"id": "task-31", "intent": "open_app", "route": "desktop", "sent": True, "ok": True},
            {"id": "task-34", "intent": "line_read", "route": "desktop", "sent": True, "ok": True},
        ],
        "next_actions": [
            "LINE send remains untested; test only in a disposable chat with --include-send --i-understand-line-send."
        ],
        "privacy": "task_ids_intents_routes_statuses_timings_only_no_prompts_no_line_content_no_paths_no_accounts",
        "honesty": "只有透過真實產品 UI 並加上 operator confirmation 執行時，才算正式實機證據。",
    })

    report = dashboard_mod.dashboard(tmp_path)

    session = report["local_operation_field_session"]
    assert session["present"] is True
    assert session["mode"] == "product_http"
    assert session["sent_count"] == 5
    assert session["include_send"] is False
    assert session["results"][1]["intent"] == "line_read"
    assert session["honesty"].startswith("只有透過真實產品 UI")
    assert any("LINE 送出尚未測試" in item for item in session["next_actions"])
    assert not any("LINE send remains" in action for action in report["next_actions"])
    assert any("LINE 送出尚未測試" in item for item in report["next_actions"])


def test_dashboard_surfaces_local_operation_field_readiness(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["live_task_and_voice_quality"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "voice_recognitions"}],
    })
    _write(tmp_path, "reports/local-operation-field-session-run.json", {
        "mode": "product_http",
        "sent_count": 5,
        "include_send": False,
        "results": [],
    })
    _write(tmp_path, "reports/local-operation-field-readiness.json", {
        "passed": True,
        "product_http": True,
        "sent_count": 5,
        "send_tested": False,
        "blockers": [],
        "warnings": ["line_send_not_tested_optional_high_risk"],
        "safe_task_checks": [{"id": "task-31", "passed": True}],
        "next_actions": [
            "Optional: test LINE send only in a disposable chat with --include-send --i-understand-line-send."
        ],
        "privacy": "task_ids_intents_routes_statuses_timings_only_no_prompts_no_line_content_no_paths_no_accounts",
    })

    report = dashboard_mod.dashboard(tmp_path)

    readiness = report["local_operation_field_readiness"]
    assert readiness["present"] is True
    assert readiness["passed"] is True
    assert readiness["send_tested"] is False
    assert readiness["warnings"] == ["line_send_not_tested_optional_high_risk"]
    assert readiness["safe_task_checks"][0]["id"] == "task-31"
    assert any("本機操作實機 readiness：" in item for item in report["next_actions"])


def test_dashboard_does_not_claim_line_readiness_when_required_line_tasks_missing(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["local_operation_field"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "voice_recognitions"}],
    })
    _write(tmp_path, "reports/local-operation-field-session-run.json", {
        "mode": "product_http",
        "sent_count": 5,
        "include_send": False,
        "results": [
            {"id": "task-31", "intent": "open_app", "route": "desktop", "sent": True, "ok": True},
        ],
    })
    _write(tmp_path, "reports/local-operation-field-readiness.json", {
        "passed": False,
        "product_http": True,
        "sent_count": 5,
        "send_tested": False,
        "blockers": [
            "required_local_task_not_passed:task-34",
            "required_local_task_not_passed:task-35",
        ],
        "warnings": ["line_send_not_tested_optional_high_risk"],
        "safe_task_checks": [],
        "next_actions": [
            "Prepare a disposable LINE test chat, then run: python scripts/local_operation_field_session.py --operator-confirm --i-understand-line-visible --task-id task-34 --task-id task-35",
        ],
        "privacy": "task_ids_intents_routes_statuses_timings_only_no_prompts_no_line_content_no_paths_no_accounts",
    })

    report = dashboard_mod.dashboard(tmp_path)
    actions = "\n".join(report["next_actions"])

    assert "缺少 task ids：task-34, task-35" in actions
    assert "LINE read/draft/open samples are ready" not in actions


def test_dashboard_surfaces_line_visible_probe_without_titles(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["local_operation_field"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "voice_recognitions"}],
    })
    _write(tmp_path, "reports/line-visible-probe.json", {
        "ready_for_line_visible_sampling": False,
        "active_window_available": True,
        "active_app_is_line": False,
        "line_window_present": True,
        "line_window_count": 2,
        "errors": [],
        "next_actions": ["Bring the disposable/test LINE chat to the foreground before running task-34/task-35."],
        "privacy": "no_titles_no_messages_no_screenshots_no_clipboard_no_accounts_no_paths",
    })

    report = dashboard_mod.dashboard(tmp_path)
    probe = report["line_visible_probe"]

    assert probe["present"] is True
    assert probe["ready_for_line_visible_sampling"] is False
    assert probe["line_window_present"] is True
    assert "私人客戶" not in str(probe)
    assert probe["privacy"] == "no_titles_no_messages_no_screenshots_no_clipboard_no_accounts_no_paths"


def test_dashboard_adds_line_visible_probe_next_action_for_missing_line_samples(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["local_operation_field"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": True,
        "missing_samples": [],
    })
    _write(tmp_path, "reports/field-acceptance-status.json", {
        "all_passed": True,
        "passed_count": 8,
        "total_count": 8,
        "missing_checks": [],
    })
    _write(tmp_path, "reports/local-operation-field-readiness.json", {
        "passed": False,
        "product_http": True,
        "sent_count": 5,
        "send_tested": False,
        "blockers": [
            "required_local_task_not_passed:task-34",
            "required_local_task_not_passed:task-35",
        ],
        "warnings": [],
        "safe_task_checks": [],
        "next_actions": [
            "Prepare a disposable LINE test chat, then run: python scripts/local_operation_field_session.py --operator-confirm --i-understand-line-visible --task-id task-34 --task-id task-35",
        ],
    })
    _write(tmp_path, "reports/line-visible-probe.json", {
        "ready_for_line_visible_sampling": True,
        "active_window_available": True,
        "active_app_is_line": True,
        "line_window_present": True,
        "line_window_count": 1,
        "errors": [],
        "next_actions": [
            "LINE is in the foreground. Use only a disposable/test chat, then run local_operation_field_session.py for task-34/task-35.",
        ],
        "privacy": "no_titles_no_messages_no_screenshots_no_clipboard_no_accounts_no_paths",
    })

    report = dashboard_mod.dashboard(tmp_path)
    actions = "\n".join(report["next_actions"])

    assert "LINE 可見畫面 probe：" in actions
    assert "私人客戶" not in actions


def test_dashboard_reports_skill_marketplace_live_smoke_and_empty_market_next_action(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["live_task_and_voice_quality"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "voice_recognitions"}],
    })
    _write(tmp_path, "reports/skill-marketplace-live-smoke.json", {
        "site": "https://twfzai.com",
        "ok": True,
        "cross_user_verified": False,
        "read_only": {
            "skill_count": 0,
            "checks": [{
                "name": "public_skill_download_zip",
                "skipped": True,
                "reason": "marketplace_empty",
            }],
        },
        "publish_test_skill": {"skipped": True, "reason": "not_requested"},
        "privacy": "no_passwords_tokens_emails_or_skill_private_content_in_report",
    })

    report = dashboard_mod.dashboard(tmp_path)

    smoke = report["skill_marketplace_live_smoke"]
    assert smoke["present"] is True
    assert smoke["ok"] is True
    assert smoke["cross_user_verified"] is False
    assert smoke["skill_count"] == 0
    assert any("--publish-test-skill" in item for item in report["next_actions"])


def test_dashboard_surfaces_skill_marketplace_publish_evidence_when_public_list_is_empty(tmp_path, monkeypatch):
    identity = {
        "release_version": "0.1.16",
        "git_commit": "a" * 40,
        "quality_session_id": "marketplace-test-session",
    }
    monkeypatch.setattr(
        "app.runtime.quality_session.event_identity", lambda create=False: identity
    )

    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 60,
        "missing_required_gates": ["live_task_and_voice_quality"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": False,
        "missing_samples": [{"name": "voice_recognitions"}],
    })
    _write(tmp_path, "reports/skill-marketplace-live-smoke.json", {
        **identity,
        "generated_at": "2026-08-12T00:00:00+00:00",
        "site": "https://twfzai.com",
        "ok": True,
        "cross_user_verified": True,
        "marketplace_evidence": {
            "public_list_skill_count": 1,
            "visible_public_skill_count": 1,
            "installable_public_skill_count": 1,
            "failed_public_skill_count": 0,
            "read_only_download_install_verified": True,
            "publish_test_skill_verified": True,
            "cleanup_verified": True,
            "verified_public_skill_count": 1,
            "latest_verified_skill": {
                "source": "publish_test_skill",
                "skill_id": "live_smoke_abc",
                "row_id": 9,
            },
            "cross_user_learning_verified": True,
        },
        "read_only": {"skill_count": 1},
        "publish_test_skill": {
            "ok": True,
            "cross_user_verified": True,
            "skill_id": "live_smoke_abc",
            "row_id": 9,
        },
        "privacy": "no_passwords_tokens_emails_or_skill_private_content_in_report",
    })

    report = dashboard_mod.dashboard(tmp_path)

    evidence = report["skill_marketplace_live_smoke"]["marketplace_evidence"]
    assert report["skill_marketplace_live_smoke"]["skill_count"] == 1
    assert evidence["verified_public_skill_count"] == 1
    assert evidence["publish_test_skill_verified"] is True
    assert evidence["cross_user_learning_verified"] is True


def test_dashboard_surfaces_skill_marketplace_preflight(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["skill_marketplace_cross_user"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": True,
        "missing_samples": [],
    })
    _write(tmp_path, "reports/skill-marketplace-preflight.json", {
        "passed": True,
        "failed_checks": [],
        "upload": {"ok": True},
        "queue": {"queued_before": 1, "retry_uploaded": 1, "retry_remaining": 0},
        "market": {
            "list_ok": True,
            "list_count": 1,
            "zip_install_ok": True,
            "install_source": "download_zip",
        },
        "user_taught_auto_upload": {
            "preview_reason": "skill_teach_preview",
            "confirm_reason": "skill_learned",
            "queued_when_logged_out": 1,
            "reasons": ["not_logged_in"],
            "privacy": "counts_and_reason_codes_only_no_token_no_skill_content",
        },
        "evidence_kind": "offline_contract_preflight_not_live_website_evidence",
        "privacy": "booleans_counts_status_and_reason_codes_only_no_token_no_email_no_skill_content_no_paths",
    })

    report = dashboard_mod.dashboard(tmp_path)

    preflight = report["skill_marketplace_preflight"]
    assert preflight["present"] is True
    assert preflight["passed"] is True
    assert preflight["queue"]["retry_uploaded"] == 1
    assert preflight["market"]["install_source"] == "download_zip"
    assert preflight["user_taught_auto_upload"]["confirm_reason"] == "skill_learned"
    assert preflight["user_taught_auto_upload"]["queued_when_logged_out"] == 1
    assert preflight["evidence_kind"] == "offline_contract_preflight_not_live_website_evidence"


def test_dashboard_explains_missing_desktop_token_for_skill_marketplace_publish(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["skill_marketplace_cross_user"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": True,
        "missing_samples": [],
    })
    _write(tmp_path, "reports/field-acceptance-status.json", {
        "all_passed": False,
        "passed_count": 0,
        "total_count": 1,
        "missing_checks": [],
    })
    _write(tmp_path, "reports/skill-marketplace-live-smoke.json", {
        "site": "https://twfzai.com",
        "ok": False,
        "cross_user_verified": False,
        "desktop_token_status": {
            "use_desktop_token": True,
            "present": True,
            "valid": False,
            "status": 401,
            "reason": "invalid_or_expired",
            "privacy": "no_token_no_email_no_user_payload",
        },
        "read_only": {
            "skill_count": 0,
            "checks": [],
        },
        "publish_test_skill": {
            "ok": False,
            "skipped": True,
            "reason": "missing_author_credentials_or_valid_desktop_token",
        },
        "privacy": "no_passwords_tokens_emails_or_skill_private_content_in_report",
    })

    report = dashboard_mod.dashboard(tmp_path)

    assert any("桌面登入 token" in item for item in report["next_actions"])
    assert any("--use-desktop-token" in item for item in report["next_actions"])
    assert any("--publish-test-skill" in item for item in report["next_actions"])
    assert report["skill_marketplace_live_smoke"]["desktop_token_status"]["valid"] is False


def test_dashboard_surfaces_public_release_packet_for_official_deploy(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["live_task_and_voice_quality"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/official-site-readiness.json", {
        "required_ok": False,
        "checks": [{
            "name": "version_api_matches_current_installer",
            "required": True,
            "ok": False,
        }],
    })
    _write(tmp_path, "reports/public-release-packet.json", {
        "ok": True,
        "release": {
            "tag": "v0.0.62",
            "asset_name": "XiaoyanAI-Setup.exe",
            "download_url": "https://github.com/o/r/releases/download/v0.0.62/XiaoyanAI-Setup.exe",
            "asset_probe": {"ok": False, "status": 404, "reason": "http_error"},
        },
        "render_env": {
            "LATEST_APP_VERSION": "0.0.62",
            "WIN_DOWNLOAD_URL": "https://github.com/o/r/releases/download/v0.0.62/XiaoyanAI-Setup.exe",
            "WIN_DOWNLOAD_SHA256": "c" * 64,
        },
        "privacy": "no_tokens_no_passwords_no_user_data",
    })

    report = dashboard_mod.dashboard(tmp_path)

    assert report["stage"] == "deploy_official_site"
    assert report["public_release"]["present"] is True
    assert report["public_release"]["release"]["tag"] == "v0.0.62"
    assert any("status=404" in item for item in report["next_actions"])
    assert any("GitHub Release v0.0.62" in item for item in report["next_actions"])
    assert any("LATEST_APP_VERSION=0.0.62" in item for item in report["next_actions"])
    assert any("WIN_DOWNLOAD_URL=https://github.com/o/r/releases/download/v0.0.62/XiaoyanAI-Setup.exe" in item
               for item in report["next_actions"])


def test_dashboard_does_not_ask_for_github_release_when_public_installer_url_is_live(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["official_site_update"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/official-site-readiness.json", {
        "required_ok": False,
        "checks": [{
            "name": "version_api_matches_current_installer",
            "required": True,
            "ok": False,
        }],
    })
    _write(tmp_path, "reports/public-release-packet.json", {
        "ok": True,
        "release": {
            "tag": "v0.0.63",
            "asset_name": "XiaoyanAI-Setup.exe",
            "download_url": "https://raw.githubusercontent.com/o/r/main/downloads/0.0.63/XiaoyanAI-Setup.exe",
            "asset_probe": {"ok": True, "status": 200, "content_length": "123"},
        },
        "render_env": {
            "LATEST_APP_VERSION": "0.0.63",
            "WIN_DOWNLOAD_URL": "https://raw.githubusercontent.com/o/r/main/downloads/0.0.63/XiaoyanAI-Setup.exe",
            "WIN_DOWNLOAD_SHA256": "d" * 64,
        },
    })

    report = dashboard_mod.dashboard(tmp_path)

    assert any("公開安裝檔 URL 已可下載" in item for item in report["next_actions"])
    assert not any("請建立或更新 GitHub Release" in item for item in report["next_actions"])


def test_dashboard_prefers_synced_web_manifest_over_env_instructions(tmp_path):
    root = tmp_path / "newxiaoyan"
    web = tmp_path / "xiaoyan-web"
    _write(root, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["official_site_update"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(root, "reports/official-site-readiness.json", {
        "required_ok": False,
        "checks": [{
            "name": "version_api_matches_current_installer",
            "required": True,
            "ok": False,
        }],
    })
    _write(root, "dist/installer-report.json", {
        "version": "0.0.63",
        "sha256": "e" * 64,
    })
    _write(root, "reports/public-release-packet.json", {
        "ok": True,
        "release": {
            "tag": "v0.0.63",
            "asset_name": "XiaoyanAI-Setup.exe",
            "download_url": "https://raw.githubusercontent.com/o/r/main/downloads/0.0.63/XiaoyanAI-Setup.exe",
            "asset_probe": {"ok": True, "status": 200},
        },
        "render_env": {
            "LATEST_APP_VERSION": "0.0.63",
            "WIN_DOWNLOAD_URL": "https://raw.githubusercontent.com/o/r/main/downloads/0.0.63/XiaoyanAI-Setup.exe",
            "WIN_DOWNLOAD_SHA256": "e" * 64,
        },
    })
    _write(web, "release_manifest.json", {
        "version": "0.0.63",
        "download_url": "https://raw.githubusercontent.com/o/r/main/downloads/0.0.63/XiaoyanAI-Setup.exe",
        "sha256": "e" * 64,
    })

    report = dashboard_mod.dashboard(root)

    assert report["web_release_manifest"]["matches_current_release"] is True
    assert any("release_manifest.json 已符合目前安裝檔" in item for item in report["next_actions"])
    assert not any(item.startswith("請更新 Render env：") for item in report["next_actions"])


def test_dashboard_flags_stale_field_packet(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["physical_field_matrix"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": True,
        "missing_samples": [],
    })
    _write(tmp_path, "reports/field-acceptance-status.json", {
        "all_passed": False,
        "passed_count": 0,
        "total_count": 8,
        "missing_count": 1,
        "missing_checks": [{
            "check_id": "windows_10_clean_install",
            "record_command": "record windows 10",
        }],
        "next_missing_check": {
            "check_id": "windows_10_clean_install",
            "record_command": "record windows 10",
        },
        "next_record_command": "record windows 10",
    })
    _write(tmp_path, "dist/installer-report.json", {
        "sha256": "installer-current",
        "version": "0.0.62",
        "signing": {"signed": False},
    })
    _write(tmp_path, "dist/release-report.json", {"sha256": "zip-current"})
    _write(tmp_path, "reports/field-acceptance-packet.json", {
        "artifacts": {"installer_sha256": "installer-old", "clean_zip_sha256": "zip-current"},
    })

    report = dashboard_mod.dashboard(tmp_path)

    assert report["stage"] == "collect_physical_field_records"
    assert report["field_acceptance"]["packet"]["present"] is True
    assert report["field_acceptance"]["packet"]["current"] is False
    assert report["field_acceptance"]["missing_count"] == 1
    assert report["field_acceptance"]["next_missing_check"]["check_id"] == "windows_10_clean_install"
    assert report["field_acceptance"]["next_record_command"] == "record windows 10"
    assert any("field_acceptance_packet.py" in item for item in report["next_actions"])


def test_dashboard_refreshes_live_soak_instead_of_using_stale_gap_snapshot(tmp_path):
    now = dt.datetime.now().replace(microsecond=0)
    started = now - dt.timedelta(hours=1)
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["eight_hour_soak"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/release-gap-summary.json", {
        "live_soak": {
            "running": True,
            "healthy_now": True,
            "remaining_s_for_8h": 28000,
            "sample_count": 5,
            "failure_count": 0,
            "last_sample_age_s": 999,
        },
    })
    _write(tmp_path, "reports/standby-soak-live-current.json", {
        "running": True,
        "started_at": started.isoformat(),
        "failures": [],
        "samples": [
            {
                "at": now.isoformat(),
                "service_state": "ready",
                "keepalive_running": True,
                "tts_available": True,
                "supervisor_restart_count": 0,
            }
        ],
    })

    report = dashboard_mod.dashboard(tmp_path)

    assert report["stage"] == "waiting_for_8h_soak"
    assert report["live_soak"]["sample_count"] == 1
    assert report["live_soak"]["remaining_s_for_8h"] <= 25200.0
    assert report["live_soak"]["last_sample_age_s"] != 999


def test_dashboard_reports_stale_soak_monitor_before_waiting(tmp_path):
    stale_at = dt.datetime.now().replace(microsecond=0) - dt.timedelta(minutes=10)
    started = stale_at - dt.timedelta(hours=1)
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["eight_hour_soak"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/standby-soak-live-current.json", {
        "running": True,
        "started_at": started.isoformat(),
        "failures": [],
        "samples": [
            {
                "at": stale_at.isoformat(),
                "service_state": "ready",
                "keepalive_running": True,
                "tts_available": True,
                "supervisor_restart_count": 0,
            }
        ],
    })

    report = dashboard_mod.dashboard(tmp_path)

    assert report["stage"] == "restart_stale_soak_monitor"
    assert report["live_soak"]["stale"] is True
    assert report["live_soak"]["stale_after_s"] == 180
    assert any("stale" in item.lower() for item in report["next_actions"])


def test_dashboard_reports_packaging_first_when_installer_integrity_fails(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 20,
        "missing_required_gates": ["package_and_architecture"],
        "installer_integrity": {"passed": False, "validation": "installer_sha_mismatch"},
    })

    report = dashboard_mod.dashboard(tmp_path)

    assert report["stage"] == "fix_packaging"
    assert report["installer_integrity"]["validation"] == "installer_sha_mismatch"


def test_dashboard_refreshes_stale_formal_gate_before_stage(tmp_path, monkeypatch):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 20,
        "missing_required_gates": ["package_and_architecture"],
        "installer_integrity": {
            "passed": False,
            "installer_sha256": "old-sha",
            "validation": "installer_sha_mismatch",
        },
    })
    _write(tmp_path, "dist/installer-report.json", {
        "sha256": "new-sha",
        "version": "0.0.62",
        "signing": {"signed": False},
    })
    monkeypatch.setattr(dashboard_mod.release_gap_summary.formal_release_gate,
                        "evaluate", lambda root: {
                            "release_gate_passed": False,
                            "evidence_score": 40,
                            "missing_required_gates": ["eight_hour_soak"],
                            "installer_integrity": {
                                "passed": True,
                                "installer_sha256": "new-sha",
                                "validation": "verified",
                            },
                            "quality_scorecard": {
                                "sample_requirements": {},
                                "sample_progress": {},
                            },
                            "field_checks": [],
                        })

    report = dashboard_mod.dashboard(tmp_path)

    assert report["stage"] != "fix_packaging"
    assert report["installer_integrity"]["installer_sha256"] == "new-sha"
    assert report["installer_integrity"]["validation"] == "verified"


def test_dashboard_reports_ready_to_publish_when_formal_gate_passes(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": True,
        "evidence_score": 100,
        "missing_required_gates": [],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": True,
        "measured_score": 100,
        "missing_samples": [],
    })
    _write(tmp_path, "reports/field-acceptance-status.json", {
        "all_passed": True,
        "passed_count": 8,
        "total_count": 8,
        "missing_checks": [],
    })

    report = dashboard_mod.dashboard(tmp_path)

    assert report["stage"] == "ready_to_publish"
    assert report["next_actions"] == ["執行：python scripts/formal_release_gate.py --enforce"]


def test_dashboard_surfaces_package_smoke_reports(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 55,
        "missing_required_gates": ["eight_hour_soak"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/package-coldstart-report.json", {
        "ok": True,
        "boots": [{"ok": True, "ready_s": 3.1}],
        "packaged_understanding": {"ok": True, "case_accuracy": 1.0},
        "package_unchanged": True,
        "runtime_external_to_package": True,
        "unicode_space_path_preflight": True,
        "honesty": "does_not_replace_physical_windows_installer_microphone_or_signed_in_web_tests",
    })
    _write(tmp_path, "reports/package-update-report.json", {
        "ok": True,
        "checks": {
            "assistant_name_preserved": True,
            "memory_preserved": True,
            "desktop_auth_and_preferences_preserved": True,
        },
        "preservation_check_count": 5,
        "honesty": "package_tree_replacement_test_not_physical_windows_installer_upgrade",
    })

    report = dashboard_mod.dashboard(tmp_path)

    coldstart = report["package_coldstart_smoke"]
    update = report["package_update_smoke"]
    assert coldstart["present"] is True
    assert coldstart["ok"] is True
    assert coldstart["unicode_space_path_preflight"] is True
    assert coldstart["honesty"].startswith("這是安裝包自動煙霧測試")
    assert update["present"] is True
    assert update["checks"]["assistant_name_preserved"] is True
    assert update["honesty"].startswith("這是 package tree 更新保留狀態測試")
    assert not any("package_coldstart_smoke.py" in action for action in report["next_actions"])


def test_dashboard_surfaces_production_acceptance_summary(tmp_path):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 55,
        "missing_required_gates": ["physical_field_matrix"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    _write(tmp_path, "reports/field-quality-readiness.json", {
        "evidence_ready": True,
        "missing_samples": [],
    })
    _write(tmp_path, "reports/production-acceptance-package.json", {
        "ok": True,
        "automated_ok": True,
        "field_ready": False,
        "release_ready": False,
        "summary": {
            "automated_passed": 6,
            "automated_total": 6,
            "not_applicable": 0,
            "manual_required": 8,
            "field_ready": False,
        },
        "manual_required": [
            {
                "check_id": "windows_10_clean_install",
                "label_zh": "Windows 10 乾淨電腦安裝，一般使用者權限",
                "validation": "record_missing",
            },
            {
                "check_id": "physical_microphone_stt_tts",
                "label_zh": "實體麥克風、語音辨識、校準與語音播放",
                "validation": "record_missing",
            },
        ],
        "not_applicable": [],
        "honesty": "manual items are listed only when still missing; source-level automation never marks them passed",
    })

    report = dashboard_mod.dashboard(tmp_path)

    acceptance = report["production_acceptance"]
    assert acceptance["present"] is True
    assert acceptance["ok"] is True
    assert acceptance["automated_ok"] is True
    assert acceptance["field_ready"] is False
    assert acceptance["release_ready"] is False
    assert acceptance["summary"]["manual_required"] == 8
    assert [row["check_id"] for row in acceptance["manual_required"]] == [
        "windows_10_clean_install",
        "physical_microphone_stt_tts",
    ]
    assert all(row["check_id"] != "skill_marketplace_cross_user"
               for row in acceptance["manual_required"])
    assert acceptance["privacy"] == "summary_and_manual_check_ids_only_no_user_data"


def test_main_writes_default_dashboard(tmp_path, monkeypatch, capsys):
    _write(tmp_path, "reports/formal-release-gate.json", {
        "release_gate_passed": False,
        "evidence_score": 40,
        "missing_required_gates": ["eight_hour_soak"],
        "installer_integrity": {"passed": True, "validation": "verified"},
    })
    monkeypatch.setattr(dashboard_mod, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["release_dashboard.py"])

    assert dashboard_mod.main() == 0

    written = json.loads((tmp_path / "reports" / "release-dashboard.json").read_text(encoding="utf-8"))
    assert written["release_gate_passed"] is False
    assert "release_dashboard" not in capsys.readouterr().err
