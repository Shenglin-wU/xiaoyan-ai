import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import release_readiness  # noqa: E402


def test_release_readiness_source_gate_passes():
    rep = release_readiness.run_checks()

    assert rep["ok"] is True
    assert rep["error_count"] == 0
    runtime_path_check = next(
        check for check in rep["checks"]
        if check["name"] == "installer_runtime_unicode_user_path"
    )
    assert runtime_path_check["ok"] is True
    field_gate = next(
        check for check in rep["checks"]
        if check["name"] == "field_evidence_integrity_gate"
    )
    assert field_gate["ok"] is True
    auto_promote_gate = next(
        check for check in rep["checks"]
        if check["name"] == "standby_soak_auto_promote"
    )
    assert auto_promote_gate["ok"] is True
    field_session_gate = next(
        check for check in rep["checks"]
        if check["name"] == "field_quality_session_readable"
    )
    assert field_session_gate["ok"] is True
    skill_diag_gate = next(
        check for check in rep["checks"]
        if check["name"] == "skill_marketplace_diagnostics"
    )
    assert skill_diag_gate["ok"] is True
    match_gate = next(
        check for check in rep["checks"]
        if check["name"] == "installer_matches_clean_zip"
    )
    assert match_gate["ok"] is True
    sha_gate = next(
        check for check in rep["checks"]
        if check["name"] == "installer_sha256_matches_artifact"
    )
    assert sha_gate["ok"] is True


def test_release_readiness_version_format():
    assert release_readiness._version_ok("0.0.50")
    assert not release_readiness._version_ok("0.0")
    assert not release_readiness._version_ok("v0.0.50")


def test_release_readiness_rejects_stale_installer_report(monkeypatch):
    real_read = release_readiness._read

    def fake_read(path):
        if path.name == "installer-report.json":
            return '{"ok": true, "staged_files": 1, "sha256": "bad", "runtime_user_path_probe": {"ok": true, "unicode_space_path": true}}'
        return real_read(path)

    monkeypatch.setattr(release_readiness, "_read", fake_read)

    rep = release_readiness.run_checks()
    checks = {row["name"]: row for row in rep["checks"]}

    assert checks["installer_matches_clean_zip"]["ok"] is False
    assert checks["installer_sha256_matches_artifact"]["ok"] is False
