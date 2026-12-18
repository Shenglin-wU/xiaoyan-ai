from __future__ import annotations

from app.runtime import marketplace_evidence


IDENTITY = {
    "release_version": "0.1.16",
    "git_commit": "abcdef1",
    "quality_session_id": "session-current",
}


def _report(**updates):
    report = {
        **IDENTITY,
        "generated_at": "2026-08-12T10:00:00+00:00",
        "cross_user_verified": True,
        "marketplace_evidence": {
            "visible_public_skill_count": 2,
            "installable_public_skill_count": 2,
            "failed_public_skill_count": 0,
            "read_only_download_install_verified": True,
            "publish_test_skill_verified": True,
            "cleanup_verified": True,
            "cross_user_learning_verified": True,
        },
    }
    report.update(updates)
    return report


def test_old_release_evidence_cannot_pass():
    result = marketplace_evidence.validate(_report(release_version="0.1.15"), identity=IDENTITY)
    assert result["passed"] is False
    assert result["validation"] == "release_identity_mismatch"


def test_missing_commit_or_session_cannot_pass():
    report = _report()
    report.pop("git_commit")
    report.pop("quality_session_id")
    result = marketplace_evidence.validate(report, identity=IDENTITY)
    assert result["passed"] is False
    assert set(result["missing_fields"]) >= {"git_commit", "quality_session_id"}


def test_current_complete_evidence_passes_once():
    result = marketplace_evidence.validate(_report(), identity=IDENTITY)
    assert result["passed"] is True
    assert result["evidence_kind"] == "formal"


def test_partial_public_inventory_cannot_pass():
    report = _report()
    report["marketplace_evidence"]["installable_public_skill_count"] = 1
    report["marketplace_evidence"]["failed_public_skill_count"] = 1
    result = marketplace_evidence.validate(report, identity=IDENTITY)
    assert result["passed"] is False
    assert result["conditions"]["inventory_verified"] is False


def test_publish_without_cleanup_cannot_pass():
    report = _report()
    report["marketplace_evidence"]["cleanup_verified"] = False
    result = marketplace_evidence.validate(report, identity=IDENTITY)
    assert result["passed"] is False
    assert result["conditions"]["cleanup_verified"] is False
