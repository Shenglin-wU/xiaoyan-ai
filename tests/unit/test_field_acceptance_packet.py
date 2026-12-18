from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "field_acceptance_packet.py"
SPEC = importlib.util.spec_from_file_location("field_acceptance_packet", SCRIPT)
field_acceptance_packet = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(field_acceptance_packet)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_packet_uses_current_artifact_hashes_and_commands(tmp_path):
    (tmp_path / "dist").mkdir()
    (tmp_path / "reports").mkdir()
    installer = tmp_path / "dist" / "XiaoyanAI-Setup.exe"
    clean_zip = tmp_path / "dist" / "newxiaoyan-clean.zip"
    installer.write_bytes(b"installer-current")
    clean_zip.write_bytes(b"zip-current")
    (tmp_path / "dist" / "installer-report.json").write_text(json.dumps({
        "sha256": "stale-report-sha",
        "signing": {"signed": False},
    }), encoding="utf-8")
    (tmp_path / "dist" / "release-report.json").write_text(json.dumps({
        "sha256": "stale-zip-report-sha",
    }), encoding="utf-8")
    (tmp_path / "reports" / "release-dashboard.json").write_text(json.dumps({
        "stage": "waiting_for_field_evidence",
        "evidence_score": 40.0,
        "release_gate_passed": False,
        "missing_required_gates": ["physical_field_matrix", "local_operation_field"],
        "live_soak": {"healthy_now": True},
    }), encoding="utf-8")
    (tmp_path / "reports" / "local-operation-field-readiness.json").write_text(json.dumps({
        "passed": False,
        "product_http": False,
        "sent_count": 0,
        "send_tested": False,
        "blockers": ["local_operation_field_session_not_product_http"],
        "warnings": ["line_send_not_tested_optional_high_risk"],
        "next_actions": [
            "Rerun local_operation_field_session.py with --operator-confirm while Xiaoyan is running.",
            "Optional: test LINE send only in a disposable chat.",
        ],
        "privacy": "task_ids_only",
    }), encoding="utf-8")
    (tmp_path / "reports" / "standby-soak-live-current.json").write_text(json.dumps({
        "running": True,
        "started_at": "2026-07-16T10:00:00",
        "samples": [
            {
                "at": "2026-07-16T12:00:00",
                "service_state": "ready",
                "keepalive_running": True,
                "tts_available": True,
                "supervisor_restart_count": 0,
            }
        ] * 240,
        "failures": [],
    }), encoding="utf-8")

    packet = field_acceptance_packet.build_packet(tmp_path)

    assert packet["artifacts"]["installer_sha256"] == _sha(b"installer-current")
    assert packet["artifacts"]["clean_zip_sha256"] == _sha(b"zip-current")
    assert packet["artifacts"]["installer_report_sha256"] == "stale-report-sha"
    assert packet["current_gate"]["stage"] == "waiting_for_field_evidence"
    assert packet["current_gate"]["local_operation_field"]["passed"] is False
    assert packet["current_gate"]["local_operation_field"]["product_http"] is False
    assert packet["current_gate"]["local_operation_field"]["sent_count"] == 0
    assert packet["current_gate"]["local_operation_field"]["blockers"] == [
        "local_operation_field_session_not_product_http"
    ]
    assert "local_operation_field" in packet["current_gate"]["missing_required_gates"]
    assert packet["current_gate"]["live_soak"]["elapsed_s"] == 7200
    assert packet["current_gate"]["live_soak"]["sample_count"] == 240
    assert packet["privacy"] == "no_messages_audio_urls_accounts_paths_or_payloads"
    assert packet["field_checks"]
    assert all("record_field_acceptance.py --check" in row["record_command"]
               for row in packet["field_checks"] if not row["passed"])
    assert all("field_evidence_draft.py --check" in row["draft_command"]
               for row in packet["field_checks"] if not row["passed"])
    skill = next(row for row in packet["field_checks"]
                 if row["check_id"] == "skill_marketplace_cross_user")
    assert skill["label_zh"] == "A 用戶教小言技能並上傳官網，B 用戶下載並安裝學習"
    assert any("A 用戶登入小言" in step for step in skill["steps_zh"])
    assert any("upload_queue" in step for step in skill["steps_zh"])
    assert any("ZIP 安全檢查" in step and "zip slip" in step for step in skill["steps_zh"])


def test_write_packet_outputs_json_and_readable_markdown(tmp_path):
    (tmp_path / "dist").mkdir()
    (tmp_path / "reports").mkdir()
    (tmp_path / "dist" / "XiaoyanAI-Setup.exe").write_bytes(b"installer")
    (tmp_path / "dist" / "newxiaoyan-clean.zip").write_bytes(b"zip")

    result = field_acceptance_packet.write_packet(tmp_path)

    assert result["ok"] is True
    json_path = Path(result["json"])
    md_path = Path(result["markdown"])
    assert json_path.is_file()
    assert md_path.is_file()
    text = md_path.read_text(encoding="utf-8-sig")
    assert "小言 AI 正式上線實機驗收 Packet" in text
    assert "實機驗收項目" in text
    assert "A 用戶教小言技能並上傳官網，B 用戶下載並安裝學習" in text
    assert "B 用戶使用另一個帳號登入官網技能頁" in text
    assert "ZIP 安全檢查" in text
    assert "LINE" in text
    assert "local_operation_field_session.py" in text
    assert "field_evidence_draft.py" in text
    assert "資料保護" in text
    assert not field_acceptance_packet.contains_mojibake(text)


def test_packet_prefers_completed_formal_soak_evidence(tmp_path):
    (tmp_path / "dist").mkdir()
    (tmp_path / "reports").mkdir()
    (tmp_path / "dist" / "XiaoyanAI-Setup.exe").write_bytes(b"installer")
    (tmp_path / "dist" / "newxiaoyan-clean.zip").write_bytes(b"zip")
    (tmp_path / "reports" / "formal-release-gate.json").write_text(json.dumps({
        "soak": {
            "passed": True,
            "release_evidence": True,
            "source": "reports/standby-soak-8h.json",
            "duration_s": 28800.0,
            "failure_count": 0,
        }
    }), encoding="utf-8")
    (tmp_path / "reports" / "standby-soak-live-current.json").write_text(json.dumps({
        "running": False,
        "samples": [],
        "failures": ["stale"],
    }), encoding="utf-8")

    packet = field_acceptance_packet.build_packet(tmp_path)

    soak = packet["current_gate"]["live_soak"]
    assert soak["source_preference"] == "completed_formal_release_evidence"
    assert soak["duration_s"] == 28800.0
    assert soak["failure_count"] == 0


def test_readability_guard_rejects_mojibake():
    assert field_acceptance_packet.contains_mojibake("?? AI ??????")
    assert field_acceptance_packet.contains_mojibake("撠? AI 甇??銝?撖行?撽 Packet")
    assert not field_acceptance_packet.contains_mojibake("小言 AI 正式上線實機驗收 Packet")
