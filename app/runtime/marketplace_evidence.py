"""Canonical release-bound validator for skill marketplace evidence."""

from __future__ import annotations

import datetime as dt
from typing import Any

from app.runtime import quality_session


IDENTITY_FIELDS = ("release_version", "git_commit", "quality_session_id")


def validate(report: dict[str, Any], *, identity: dict[str, Any] | None = None) -> dict[str, Any]:
    expected = identity or quality_session.event_identity(create=False)
    missing = [key for key in (*IDENTITY_FIELDS, "generated_at") if not report.get(key)]
    mismatched = [
        key for key in IDENTITY_FIELDS
        if report.get(key) and str(report.get(key)) != str(expected.get(key) or "")
    ]
    try:
        generated = dt.datetime.fromisoformat(str(report.get("generated_at") or "").replace("Z", "+00:00"))
        generated_valid = generated.tzinfo is not None
    except (TypeError, ValueError):
        generated_valid = False
    if not generated_valid and "generated_at" not in missing:
        missing.append("generated_at")
    evidence = report.get("marketplace_evidence") if isinstance(
        report.get("marketplace_evidence"), dict) else {}
    visible = int(evidence.get("visible_public_skill_count") or 0)
    installable = int(evidence.get("installable_public_skill_count") or 0)
    failed = int(evidence.get("failed_public_skill_count") or 0)
    inventory_verified = bool(
        visible > 0 and installable == visible and failed == 0
        and evidence.get("read_only_download_install_verified") is True
    )
    publish_verified = evidence.get("publish_test_skill_verified") is True
    cleanup_verified = evidence.get("cleanup_verified") is True
    cross_user_verified = evidence.get("cross_user_learning_verified") is True
    verified = bool(inventory_verified and publish_verified and cleanup_verified and cross_user_verified)
    passed = bool(not missing and not mismatched and verified)
    reason = "verified" if passed else (
        "identity_missing" if missing else (
            "release_identity_mismatch" if mismatched else "marketplace_conditions_not_verified"
        )
    )
    return {
        "passed": passed,
        "validation": reason,
        "missing_fields": missing,
        "mismatched_fields": mismatched,
        "evidence_kind": "formal" if passed else "diagnostic",
        "conditions": {
            "inventory_verified": inventory_verified,
            "publish_test_skill_verified": publish_verified,
            "cleanup_verified": cleanup_verified,
            "cross_user_learning_verified": cross_user_verified,
        },
    }
