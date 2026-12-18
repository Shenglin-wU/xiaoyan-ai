from __future__ import annotations

import importlib.util
import datetime as dt
import hashlib
import json
from pathlib import Path

import pytest


_PATH = Path(__file__).resolve().parents[2] / "scripts" / "formal_release_gate.py"
_SPEC = importlib.util.spec_from_file_location("formal_release_gate", _PATH)
gate = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(gate)


_IDENTITY = {
    "release_version": gate.RELEASE_VERSION,
    "git_commit": "abcdef1",
    "quality_session_id": "formal-gate-test-session",
}


@pytest.fixture(autouse=True)
def _release_identity(monkeypatch):
    monkeypatch.setattr(gate.quality_session, "event_identity", lambda **_kwargs: dict(_IDENTITY))
    monkeypatch.setattr(gate.quality_session, "current", lambda **_kwargs: dict(_IDENTITY))
    monkeypatch.setattr(gate.quality_session, "git_commit", lambda: _IDENTITY["git_commit"])


def _write(root: Path, name: str, value: dict) -> None:
    path = root / "reports" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _seed_passing_reports(root: Path) -> None:
    identity = dict(_IDENTITY)
    _write(root, "production-acceptance-package.json", {
        "ok": True, "summary": {"automated_passed": 6, "automated_total": 6}})
    _write(root, "understanding-baseline.json", {
        "target_met": True, "case_accuracy": 1.0})
    _write(root, "stt-accuracy-baseline.json", {
        "ok": True, "recommended_by_synthetic_baseline": "small",
        "models": [{"model": "small", "mean_character_error_rate": 0.03,
                    "mean_keyword_recall": 0.95, "latency": {"p95_ms": 2100}}]})
    _write(root, "official-site-readiness.json", {
        "required_ok": True,
        "site": "https://twfzai.com",
        "checks": [
            {"name": "version_api_matches_current_installer", "required": True, "ok": True},
            {"name": "version_api_download_url_matches_current_release", "required": True, "ok": True},
        ],
        "privacy": "public_endpoints_only_no_login_no_tokens_no_user_data",
    })
    _write(root, "skill-marketplace-live-smoke.json", {
        **identity,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "cross_user_verified": True,
        "site": "https://twfzai.com",
        "read_only": {"api_ok": True, "skill_count": 1},
        "publish_test_skill": {
            "ok": True,
            "checks": [
                {"name": "desktop_token_valid", "ok": True},
                {"name": "publish_skill", "ok": True},
                {"name": "download_zip_installable", "ok": True},
            ],
        },
        "cleanup_published_test_skill": {"ok": True, "reason": "hidden"},
        "marketplace_evidence": {
            "visible_public_skill_count": 1,
            "installable_public_skill_count": 1,
            "failed_public_skill_count": 0,
            "read_only_download_install_verified": True,
            "publish_test_skill_verified": True,
            "cleanup_verified": True,
            "cross_user_learning_verified": True,
        },
        "privacy": "no_passwords_tokens_emails_or_skill_private_content_in_report",
    })
    _write(root, "local-operation-field-readiness.json", {
        "passed": True,
        "product_http": True,
        "sent_count": 5,
        "send_tested": False,
        "blockers": [],
        "warnings": ["line_send_not_tested_optional_high_risk"],
        "privacy": "task_ids_intents_routes_statuses_timings_only_no_prompts_no_line_content_no_paths_no_accounts",
    })
    dist = root / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    exe = dist / "XiaoyanAI-Setup.exe"
    exe.write_bytes(b"installer-under-test")
    installer_hash = hashlib.sha256(exe.read_bytes()).hexdigest()
    (dist / "release-report.json").write_text(json.dumps({
        "required_present": True,
        "clean_state_ok": True,
        "file_count": 486,
    }), encoding="utf-8")
    (dist / "installer-report.json").write_text(json.dumps({
        "ok": True,
        "staged_files": 486,
        "sha256": installer_hash,
        "signing": {"signed": False, "reason": "test_unsigned"},
    }), encoding="utf-8")
    (dist / "XiaoyanAI-Setup.sha256").write_text(
        f"{installer_hash}  XiaoyanAI-Setup.exe\n", encoding="utf-8")


def _seed_field_records(root: Path) -> None:
    installer = root / "dist" / "XiaoyanAI-Setup.exe"
    installer_hash = hashlib.sha256(installer.read_bytes()).hexdigest()
    records = root / "reports" / "field-evidence-records"
    records.mkdir(parents=True, exist_ok=True)
    tested_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    for index, name in enumerate(gate.FIELD_CHECKS):
        artifact_name = f"{name}-{index}.txt"
        artifact = records / artifact_name
        artifact.write_text(f"verified physical evidence for {name}", encoding="utf-8")
        build = 19045 if name == "windows_10_clean_install" else 22631
        record = {
            "schema_version": 2,
            "record_id": f"record-{index:02d}-abcdefgh",
            "check_id": name,
            "passed": True,
            "tested_at": tested_at,
            "release_version": gate.RELEASE_VERSION,
            "installer_sha256": installer_hash,
            "environment": {
                "os": "Windows",
                "windows_build": build,
                "architecture": "AMD64",
                "user_profile_has_non_ascii": True,
            },
            "evidence": {
                "artifact": artifact_name,
                "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
                "size_bytes": artifact.stat().st_size,
                "summary": "已在實體測試環境完成並核對結果",
            },
        }
        (records / f"{name}-{index}.json").write_text(
            json.dumps(record, ensure_ascii=False), encoding="utf-8")


def test_gate_stays_closed_without_live_soak_and_field_evidence(tmp_path):
    _seed_passing_reports(tmp_path)
    report = gate.evaluate(tmp_path, scorecard={
        "evidence_ready": False, "measured_score": None, "release_gate_passed": False})

    assert report["evidence_score"] == 60.0
    assert report["release_gate_passed"] is False
    assert report["soak"]["passed"] is False
    assert report["soak"]["validation"] == "report_missing"
    assert report["soak"]["evidence_kind"] == "missing"
    assert report["soak"]["release_evidence"] is False
    assert report["soak"]["promotable"] is False
    assert report["installer_integrity"]["passed"] is True
    assert report["soak"]["counts_are_diagnostic_only_until_complete"] is True
    assert report["local_operation_field"]["passed"] is True
    assert report["local_operation_field"]["validation"] == "verified"
    assert set(report["missing_required_gates"]) == {
        "live_task_and_voice_quality", "eight_hour_soak", "physical_field_matrix"}


def test_running_soak_counts_are_diagnostic_not_release_evidence(tmp_path):
    _seed_passing_reports(tmp_path)
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    _write(tmp_path, "standby-soak-8h.json", {
        "running": True, "started_at": "2026-07-16T00:00:00",
        "samples": [{"at": now} for _ in range(300)],
        "failures": []})

    report = gate.evaluate(tmp_path, scorecard={})

    assert report["required_gates"]["eight_hour_soak"] is False
    assert report["soak"]["sample_count"] == 300
    assert report["soak"]["validation"] == "still_running"
    assert report["soak"]["evidence_kind"] == "live_progress_not_release_evidence"
    assert report["soak"]["release_evidence"] is False
    assert report["soak"]["promotable"] is False
    assert report["soak"]["counts_are_diagnostic_only_until_complete"] is True


def test_stale_running_soak_is_not_reported_as_active_progress(tmp_path):
    _seed_passing_reports(tmp_path)
    _write(tmp_path, "standby-soak-8h.json", {
        "running": True, "started_at": "2026-07-16T00:00:00",
        "samples": [{"at": "2026-07-16T01:00:00"} for _ in range(300)],
        "failures": []})

    report = gate.evaluate(tmp_path, scorecard={})

    assert report["required_gates"]["eight_hour_soak"] is False
    assert report["soak"]["validation"] == "stale_running"
    assert report["soak"]["evidence_kind"] == "stale_live_progress_not_release_evidence"
    assert report["soak"]["release_evidence"] is False
    assert report["soak"]["promotable"] is False
    assert report["soak"]["last_sample_age_s"] > report["soak"]["stale_after_s"]


def test_gate_passes_only_when_every_evidence_class_is_complete(tmp_path):
    _seed_passing_reports(tmp_path)
    _write(tmp_path, "standby-soak-8h.json", {
        "running": False, "ok": True, "duration_s": 28801,
        "failure_count": 0, "sample_count": 960})
    _seed_field_records(tmp_path)
    report = gate.evaluate(tmp_path, scorecard={
        "evidence_ready": True, "measured_score": 100,
        "release_gate_passed": True})

    assert report["evidence_score"] == 100.0
    assert report["release_gate_passed"] is True
    assert report["soak"]["passed"] is True
    assert report["soak"]["validation"] == "verified"
    assert report["soak"]["evidence_kind"] == "completed_release_evidence"
    assert report["soak"]["release_evidence"] is True
    assert report["soak"]["promotable"] is True
    assert report["soak"]["counts_are_diagnostic_only_until_complete"] is False
    assert report["missing_required_gates"] == []
    assert all(
        row.get("check_id") != "skill_marketplace_cross_user"
        for row in report["field_checks"]
    )
    assert report["points"]["skill_marketplace_cross_user"] == 10.0


def test_gate_scores_local_operation_field_readiness_as_required_evidence(tmp_path):
    _seed_passing_reports(tmp_path)
    _write(tmp_path, "local-operation-field-readiness.json", {
        "passed": True,
        "product_http": True,
        "sent_count": 5,
        "send_tested": False,
        "blockers": [],
        "warnings": ["line_send_not_tested_optional_high_risk"],
        "privacy": "task_ids_intents_routes_statuses_timings_only_no_prompts_no_line_content_no_paths_no_accounts",
    })

    report = gate.evaluate(tmp_path, scorecard={
        "evidence_ready": False, "measured_score": None, "release_gate_passed": False})

    local = report["local_operation_field"]
    assert local["passed"] is True
    assert local["product_http"] is True
    assert local["sent_count"] == 5
    assert local["send_tested"] is False
    assert local["validation"] == "verified"
    assert local["evidence_kind"] == "product_http_field_evidence"
    assert local["release_gate_note"] == "diagnostic_subgate_not_scored_separately"
    assert report["points"]["local_operation_field"] == 5.0
    assert report["required_gates"]["local_operation_field"] is True


def test_gate_requires_local_operation_field_readiness(tmp_path):
    _seed_passing_reports(tmp_path)
    (tmp_path / "reports" / "local-operation-field-readiness.json").unlink()
    _write(tmp_path, "standby-soak-8h.json", {
        "running": False, "ok": True, "duration_s": 28801,
        "failure_count": 0, "sample_count": 960})
    _seed_field_records(tmp_path)

    report = gate.evaluate(tmp_path, scorecard={
        "evidence_ready": True, "measured_score": 100,
        "release_gate_passed": True})

    assert report["release_gate_passed"] is False
    assert report["required_gates"]["local_operation_field"] is False
    assert report["points"]["local_operation_field"] == 0.0
    assert "local_operation_field" in report["missing_required_gates"]
    assert report["local_operation_field"]["validation"] == "report_missing"


def test_field_check_needs_timestamp_and_evidence_not_just_boolean(tmp_path):
    _seed_passing_reports(tmp_path)
    report = gate.evaluate(tmp_path, scorecard={})

    first = report["field_checks"][0]
    assert first["passed"] is False
    assert first["evidence_present"] is False
    assert first["validation"] == "record_missing"


def test_field_record_is_rejected_after_artifact_tampering(tmp_path):
    _seed_passing_reports(tmp_path)
    _seed_field_records(tmp_path)
    records = tmp_path / "reports" / "field-evidence-records"
    first_record = json.loads(next(records.glob("windows_10_clean_install-*.json")).read_text(
        encoding="utf-8"))
    (records / first_record["evidence"]["artifact"]).write_text("tampered", encoding="utf-8")

    report = gate.evaluate(tmp_path, scorecard={})

    first = report["field_checks"][0]
    assert first["passed"] is False
    assert first["validation"] == "artifact_integrity_failed"


def test_package_gate_rejects_stale_installer(tmp_path):
    _seed_passing_reports(tmp_path)
    (tmp_path / "dist" / "installer-report.json").write_text(json.dumps({
        "ok": True,
        "staged_files": 1,
        "sha256": "0" * 64,
    }), encoding="utf-8")

    report = gate.evaluate(tmp_path, scorecard={
        "evidence_ready": False, "measured_score": None, "release_gate_passed": False})

    assert report["required_gates"]["package_and_architecture"] is False
    assert report["installer_integrity"]["passed"] is False
    assert report["installer_integrity"]["validation"] in {
        "installer_clean_zip_mismatch", "installer_sha_mismatch"}


def test_official_site_report_is_rejected_when_generated_for_old_installer(tmp_path):
    _seed_passing_reports(tmp_path)
    _write(tmp_path, "official-site-readiness.json", {
        "required_ok": True,
        "site": "https://twfzai.com",
        "checks": [
            {
                "name": "version_api_matches_current_installer",
                "required": True,
                "ok": True,
                "expected": {"version": "0.0.63", "sha256": "a" * 64},
            },
            {"name": "version_api_download_url_matches_current_release", "required": True, "ok": True},
        ],
        "privacy": "public_endpoints_only_no_login_no_tokens_no_user_data",
    })

    report = gate.evaluate(tmp_path, scorecard={
        "evidence_ready": False, "measured_score": None, "release_gate_passed": False})

    assert report["required_gates"]["official_site_update"] is False
    assert report["official_site"]["passed"] is False
    assert report["official_site"]["validation"] == "stale_installer_metadata"
    assert report["official_site"]["failed_required_checks"] == [
        "version_api_matches_current_installer"]
    assert report["official_site"]["stale_reasons"] == ["installer_sha_changed"]


def test_gate_requires_current_official_site_and_skill_marketplace(tmp_path):
    _seed_passing_reports(tmp_path)
    _write(tmp_path, "official-site-readiness.json", {
        "required_ok": False,
        "site": "https://twfzai.com",
        "checks": [
            {"name": "version_api_matches_current_installer", "required": True, "ok": False},
        ],
        "privacy": "public_endpoints_only_no_login_no_tokens_no_user_data",
    })
    _write(tmp_path, "skill-marketplace-live-smoke.json", {
        "cross_user_verified": False,
        "site": "https://twfzai.com",
        "read_only": {"api_ok": True, "skill_count": 0},
        "publish_test_skill": {
            "ok": False,
            "reason": "missing_author_credentials_or_valid_desktop_token",
            "checks": [{"name": "desktop_token_valid", "ok": False}],
        },
    })
    _write(tmp_path, "standby-soak-8h.json", {
        "running": False, "ok": True, "duration_s": 28801,
        "failure_count": 0, "sample_count": 960})
    _seed_field_records(tmp_path)

    report = gate.evaluate(tmp_path, scorecard={
        "evidence_ready": True, "measured_score": 100,
        "release_gate_passed": True})

    assert report["release_gate_passed"] is False
    assert report["required_gates"]["official_site_update"] is False
    assert report["required_gates"]["skill_marketplace_cross_user"] is False
    assert report["official_site"]["failed_required_checks"] == [
        "version_api_matches_current_installer"]
    assert report["skill_marketplace"]["reason"] == "missing_author_credentials_or_valid_desktop_token"
    assert set(report["missing_required_gates"]) == {
        "official_site_update", "skill_marketplace_cross_user"}


def test_gate_rejects_unversioned_skill_marketplace_evidence(tmp_path):
    _seed_passing_reports(tmp_path)
    _write(tmp_path, "skill-marketplace-live-smoke.json", {
        "cross_user_verified": False,
        "site": "https://twfzai.com",
        "read_only": {"api_ok": True, "skill_count": 0},
        "publish_test_skill": {"skipped": True, "reason": "not_requested"},
    })
    _write(tmp_path, "skill-marketplace-live-smoke-verified.json", {
        "site": "https://twfzai.com",
        "cross_user_verified": True,
        "read_only": {"api_ok": True, "skill_count": 0},
        "marketplace_evidence": {
            "public_list_skill_count": 0,
            "read_only_download_install_verified": False,
            "publish_test_skill_verified": True,
            "cross_user_learning_verified": True,
            "verified_public_skill_count": 1,
            "latest_verified_skill": {
                "source": "publish_test_skill",
                "skill_id": "live_smoke_abc",
                "row_id": 9,
            },
        },
        "publish_test_skill": {
            "ok": True,
            "cross_user_verified": True,
            "skill_id": "live_smoke_abc",
            "row_id": 9,
        },
    })
    _write(tmp_path, "standby-soak-8h.json", {
        "running": False, "ok": True, "duration_s": 28801,
        "failure_count": 0, "sample_count": 960})
    _seed_field_records(tmp_path)

    report = gate.evaluate(tmp_path, scorecard={
        "evidence_ready": True, "measured_score": 100,
        "release_gate_passed": True})

    assert report["required_gates"]["skill_marketplace_cross_user"] is False
    assert report["skill_marketplace"]["passed"] is False
    assert report["skill_marketplace"]["evidence_kind"] == "diagnostic"
    assert report["skill_marketplace"]["public_list_skill_count"] == 0
    assert report["skill_marketplace"]["skill_count"] == 0
    assert report["skill_marketplace"]["verified_public_skill_count"] == 1
    assert report["skill_marketplace"]["publish_test_skill_verified"] is True
    assert report["skill_marketplace"]["cross_user_learning_verified"] is True
    assert report["skill_marketplace"]["latest_verified_skill"] == {
        "source": "publish_test_skill",
        "skill_id": "live_smoke_abc",
        "row_id": 9,
    }


def test_gate_never_promotes_legacy_publish_smoke(tmp_path):
    _seed_passing_reports(tmp_path)
    _write(tmp_path, "skill-marketplace-live-smoke.json", {
        "site": "https://twfzai.com",
        "cross_user_verified": True,
        "read_only": {"api_ok": True, "skill_count": 0},
        "publish_test_skill": {
            "ok": True,
            "cross_user_verified": True,
            "skill_id": "live_smoke_legacy",
            "row_id": 12,
        },
    })
    _write(tmp_path, "standby-soak-8h.json", {
        "running": False, "ok": True, "duration_s": 28801,
        "failure_count": 0, "sample_count": 960})
    _seed_field_records(tmp_path)

    report = gate.evaluate(tmp_path, scorecard={
        "evidence_ready": True, "measured_score": 100,
        "release_gate_passed": True})

    assert report["skill_marketplace"]["passed"] is False
    assert report["skill_marketplace"]["validation"] == "identity_missing"
    assert report["skill_marketplace"]["public_list_skill_count"] == 0
    assert report["skill_marketplace"]["verified_public_skill_count"] == 0
    assert report["skill_marketplace"]["latest_verified_skill"] == {}


@pytest.mark.parametrize(
    ("field", "value"),
    (("release_version", "old"), ("git_commit", "deadbee"),
     ("quality_session_id", "other-session")),
)
def test_gate_blocks_release_identity_mismatch(monkeypatch, tmp_path, field, value):
    identity = dict(_IDENTITY)
    identity[field] = value
    monkeypatch.setattr(gate.quality_session, "current", lambda **_kwargs: identity)
    monkeypatch.setattr(
        gate.quality_session, "event_identity", lambda **_kwargs: dict(_IDENTITY)
    )

    report = gate.evaluate(tmp_path, scorecard={})

    assert report["release_gate_passed"] is False
    assert field in report["identity_mismatch"]


def test_canonical_report_is_atomic_utf8_json(monkeypatch, tmp_path):
    destination = tmp_path / "reports" / "formal-release-gate.json"
    monkeypatch.setattr(gate, "CANONICAL_OUTPUT", destination)
    monkeypatch.setattr(gate, "evaluate", lambda: {
        **_IDENTITY,
        "generated_at": "2026-08-12T00:00:00+00:00",
        "evidence_score": 70.0,
        "release_gate_passed": False,
        "message": "繁體中文證據",
    })
    monkeypatch.setattr("sys.argv", ["formal_release_gate.py"])

    assert gate.main() == 0
    loaded = json.loads(destination.read_text(encoding="utf-8"))
    assert loaded["message"] == "繁體中文證據"
    assert list(destination.parent.glob("*.tmp")) == []


def test_gate_cli_rejects_legacy_output_argument(monkeypatch):
    monkeypatch.setattr("sys.argv", [
        "formal_release_gate.py", "--output", "reports/formal-release-gate-p0.json",
    ])
    with pytest.raises(SystemExit) as exc:
        gate.main()
    assert exc.value.code == 2
