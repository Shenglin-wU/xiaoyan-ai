"""Aggregate every release proof into one honest 100-point evidence gate.

This does not turn offline tests into field evidence. Missing live quality,
completed soak, or physical-machine checks keep the formal gate closed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.runtime import quality_metrics  # noqa: E402
from app.runtime.release_requirements import FIELD_CHECK_IDS  # noqa: E402
from app.runtime import marketplace_evidence, quality_session  # noqa: E402
from app import RELEASE_VERSION  # noqa: E402


# Marketplace has its own canonical release-bound gate below. Keeping it in the
# physical matrix would count the same cross-user evidence twice.
FIELD_CHECKS = tuple(row for row in FIELD_CHECK_IDS if row != "skill_marketplace_cross_user")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SOAK_STALE_AFTER_S = 180.0
CANONICAL_OUTPUT = ROOT / "reports" / "formal-release-gate.json"


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", delete=False,
            dir=path.parent, prefix=path.name + ".", suffix=".tmp",
        ) as handle:
            temporary = Path(handle.name)
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink(missing_ok=True)


def _release_identity() -> tuple[dict[str, str], list[str]]:
    session = quality_session.current(create=False) or {}
    expected = quality_session.event_identity(create=False)
    identity = {
        "release_version": str(session.get("release_version") or RELEASE_VERSION),
        "git_commit": str(session.get("git_commit") or ""),
        "quality_session_id": str(session.get("quality_session_id") or ""),
    }
    mismatches = []
    for field in ("release_version", "git_commit", "quality_session_id"):
        if not identity[field] or identity[field] != str(expected.get(field) or ""):
            mismatches.append(field)
    current_commit = quality_session.git_commit()
    if identity["git_commit"] != current_commit and "git_commit" not in mismatches:
        mismatches.append("git_commit")
    return identity, mismatches


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _valid_tested_at(value: object, *, now: dt.datetime | None = None) -> bool:
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    if parsed.tzinfo is None:
        return False
    now = now or dt.datetime.now(dt.timezone.utc)
    age = now - parsed.astimezone(dt.timezone.utc)
    return dt.timedelta(minutes=-5) <= age <= dt.timedelta(days=30)


def _parse_report_time(value: object) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _soak_last_sample(soak: dict[str, Any]) -> tuple[str | None, float | None]:
    samples = soak.get("samples")
    if not isinstance(samples, list) or not samples:
        return None, None
    last = samples[-1] if isinstance(samples[-1], dict) else {}
    raw = last.get("at") if isinstance(last, dict) else None
    parsed = _parse_report_time(raw)
    if parsed is None:
        return str(raw) if raw else None, None
    age = max(0.0, (dt.datetime.now(dt.timezone.utc) - parsed).total_seconds())
    return str(raw), round(age, 1)


def _record_valid(record: dict[str, Any], *, check_id: str, root: Path,
                  installer_sha256: str) -> tuple[bool, str]:
    if record.get("schema_version") != 2 or record.get("check_id") != check_id:
        return False, "schema_or_check_mismatch"
    if record.get("passed") is not True or not _valid_tested_at(record.get("tested_at")):
        return False, "result_or_time_invalid"
    if record.get("release_version") != RELEASE_VERSION:
        return False, "release_version_mismatch"
    if not installer_sha256 or record.get("installer_sha256") != installer_sha256:
        return False, "installer_hash_mismatch"
    environment = record.get("environment") if isinstance(record.get("environment"), dict) else {}
    if environment.get("os") != "Windows":
        return False, "not_windows_evidence"
    try:
        build = int(environment.get("windows_build") or 0)
    except (TypeError, ValueError):
        build = 0
    if build <= 0:
        return False, "windows_build_missing"
    if check_id == "windows_10_clean_install" and not (10240 <= build < 22000):
        return False, "not_windows_10_build"
    if check_id == "windows_11_clean_install" and build < 22000:
        return False, "not_windows_11_build"
    if check_id == "chinese_account_path" and environment.get("user_profile_has_non_ascii") is not True:
        return False, "non_ascii_profile_not_proven"
    evidence = record.get("evidence") if isinstance(record.get("evidence"), dict) else {}
    artifact_name = str(evidence.get("artifact") or "")
    expected_hash = str(evidence.get("sha256") or "").lower()
    summary = str(evidence.get("summary") or "").strip()
    if (not artifact_name or Path(artifact_name).name != artifact_name
            or not _SHA256_RE.fullmatch(expected_hash) or len(summary) < 8):
        return False, "evidence_metadata_invalid"
    artifact = root / "reports" / "field-evidence-records" / artifact_name
    if not artifact.is_file():
        return False, "artifact_missing"
    try:
        size = artifact.stat().st_size
        declared_size = int(evidence.get("size_bytes") or 0)
    except (OSError, TypeError, ValueError):
        return False, "artifact_unreadable"
    if size <= 0 or size != declared_size or _sha256(artifact) != expected_hash:
        return False, "artifact_integrity_failed"
    return True, "verified"


def _field_results(root: Path) -> tuple[list[dict[str, Any]], int]:
    records_dir = root / "reports" / "field-evidence-records"
    records = [_read(path) for path in sorted(records_dir.glob("*.json"))] if records_dir.is_dir() else []
    installer = root / "dist" / "XiaoyanAI-Setup.exe"
    installer_sha256 = _sha256(installer) if installer.is_file() else ""
    rows = []
    passed = 0
    for name in FIELD_CHECKS:
        candidates = [record for record in records if record.get("check_id") == name]
        validations = [(_record_valid(record, check_id=name, root=root,
                                      installer_sha256=installer_sha256), record)
                       for record in candidates]
        accepted = next((record for ((ok, _reason), record) in reversed(validations) if ok), None)
        ok = accepted is not None
        passed += int(ok)
        rows.append({
            "name": name,
            "passed": ok,
            "tested_at": accepted.get("tested_at") if accepted else None,
            "evidence_present": bool(candidates),
            "record_count": len(candidates),
            "validation": "verified" if ok else (
                validations[-1][0][1] if validations else "record_missing"),
        })
    return rows, passed


def _installer_integrity(root: Path) -> dict[str, Any]:
    """Verify the downloadable EXE matches the current verified clean ZIP build.

    This keeps the formal gate from passing on a fresh ZIP while the public
    installer is still an older artifact.
    """
    dist = root / "dist"
    release = _read(dist / "release-report.json")
    installer = _read(dist / "installer-report.json")
    exe = dist / "XiaoyanAI-Setup.exe"
    sha_file = dist / "XiaoyanAI-Setup.sha256"
    actual_sha = _sha256(exe) if exe.is_file() else ""
    reported_sha = str(installer.get("sha256") or "").strip().lower()
    sha_file_text = ""
    try:
        sha_file_text = sha_file.read_text(encoding="utf-8").lower()
    except OSError:
        sha_file_text = ""
    ok = bool(
        installer.get("ok") is True
        and release.get("required_present") is True
        and release.get("clean_state_ok") is True
        and int(installer.get("staged_files") or -1) == int(release.get("file_count") or -2)
        and actual_sha
        and reported_sha
        and actual_sha.lower() == reported_sha
        and reported_sha in sha_file_text
    )
    validation = "verified" if ok else "installer_integrity_failed"
    if not exe.is_file():
        validation = "installer_missing"
    elif not release:
        validation = "release_report_missing"
    elif not installer:
        validation = "installer_report_missing"
    elif int(installer.get("staged_files") or -1) != int(release.get("file_count") or -2):
        validation = "installer_clean_zip_mismatch"
    elif not actual_sha or actual_sha.lower() != reported_sha or reported_sha not in sha_file_text:
        validation = "installer_sha_mismatch"
    return {
        "passed": ok,
        "validation": validation,
        "release_file_count": release.get("file_count"),
        "installer_staged_files": installer.get("staged_files"),
        "clean_state_ok": release.get("clean_state_ok"),
        "installer_sha256": reported_sha,
        "actual_sha256": actual_sha.lower(),
        "signed": (installer.get("signing") or {}).get("signed"),
        "signing_reason": (installer.get("signing") or {}).get("reason"),
    }


def _soak_summary(root: Path, soak: dict[str, Any], *, soak_ok: bool) -> dict[str, Any]:
    source = root / "reports" / "standby-soak-8h.json"
    running = soak.get("running")
    duration_s = soak.get("duration_s")
    sample_count = soak.get("sample_count", len(soak.get("samples") or []))
    failure_count = soak.get("failure_count", len(soak.get("failures") or []))
    last_sample_at, last_sample_age_s = _soak_last_sample(soak)
    stale_running = (
        running is True
        and last_sample_age_s is not None
        and last_sample_age_s > _SOAK_STALE_AFTER_S
    )
    validation = "verified" if soak_ok else "missing_or_incomplete"
    evidence_kind = "completed_release_evidence" if soak_ok else "diagnostic_only"
    if not source.is_file():
        validation = "report_missing"
        evidence_kind = "missing"
    elif stale_running:
        validation = "stale_running"
        evidence_kind = "stale_live_progress_not_release_evidence"
    elif running is not False:
        validation = "still_running"
        evidence_kind = "live_progress_not_release_evidence"
    elif soak.get("ok") is not True:
        validation = "not_ok"
    elif float(duration_s or 0) < 8 * 3600:
        validation = "duration_too_short"
    elif int(failure_count or 0) != 0:
        validation = "failures_present"
    return {
        "source": str(source.relative_to(root)),
        "running": running,
        "ok": soak.get("ok"),
        "duration_s": duration_s,
        "sample_count": sample_count,
        "failure_count": failure_count,
        "last_sample_at": last_sample_at,
        "last_sample_age_s": last_sample_age_s,
        "stale_after_s": _SOAK_STALE_AFTER_S,
        "passed": soak_ok,
        "validation": validation,
        "evidence_kind": evidence_kind,
        "release_evidence": soak_ok,
        "promotable": bool(
            running is False
            and soak.get("ok") is True
            and float(duration_s or 0) >= 8 * 3600
            and int(failure_count or 0) == 0
        ),
        "counts_are_diagnostic_only_until_complete": not soak_ok,
    }


def _official_site_result(root: Path) -> dict[str, Any]:
    report = _read(root / "reports" / "official-site-readiness.json")
    installer = _read(root / "dist" / "installer-report.json")
    expected_sha = str(installer.get("sha256") or "").strip().lower()
    expected_version = str(installer.get("version") or "").strip()
    version_check = next((
        row for row in report.get("checks") or []
        if isinstance(row, dict) and row.get("name") == "version_api_matches_current_installer"
    ), {})
    check_expected = (
        version_check.get("expected") if isinstance(version_check.get("expected"), dict) else {}
    )
    report_sha = str(check_expected.get("sha256") or "").strip().lower()
    report_version = str(check_expected.get("version") or "").strip()
    stale_reasons = []
    if expected_sha and report_sha and report_sha != expected_sha:
        stale_reasons.append("installer_sha_changed")
    if expected_version and report_version and report_version != expected_version:
        stale_reasons.append("installer_version_changed")
    stale = bool(stale_reasons)
    passed = bool(report.get("required_ok") is True and not stale)
    failed = [
        row.get("name")
        for row in report.get("checks") or []
        if isinstance(row, dict) and row.get("required") and row.get("ok") is not True
    ]
    if stale and "version_api_matches_current_installer" not in failed:
        failed.append("version_api_matches_current_installer")
    return {
        "present": bool(report),
        "passed": passed,
        "site": report.get("site"),
        "validation": "verified" if passed else (
            "report_missing" if not report else (
                "stale_installer_metadata" if stale else "required_checks_failed"
            )
        ),
        "failed_required_checks": failed,
        "stale_reasons": stale_reasons,
        "expected_installer": {
            "version": expected_version,
            "sha256": expected_sha,
        },
        "report_expected": {
            "version": report_version,
            "sha256": report_sha,
        },
        "privacy": report.get("privacy") or "public_endpoints_only_no_user_data",
    }


def _skill_marketplace_result(root: Path) -> dict[str, Any]:
    reports_dir = root / "reports"
    candidates = []
    try:
        paths = sorted(reports_dir.glob("skill-marketplace-live-smoke*.json"))
    except OSError:
        paths = []
    if not paths:
        paths = [reports_dir / "skill-marketplace-live-smoke.json"]
    for path in paths:
        report = _read(path)
        if report:
            report["_source"] = str(path)
            candidates.append(report)
    identity = quality_session.event_identity(create=False)
    validations = [(marketplace_evidence.validate(item, identity=identity), item) for item in candidates]
    verified = [item for validation, item in validations if validation["passed"]]
    diagnostic = next((item for item in candidates if item.get("cross_user_verified") is True), {})
    report = verified[0] if verified else (diagnostic or (candidates[-1] if candidates else {}))
    publish = report.get("publish_test_skill") if isinstance(report.get("publish_test_skill"), dict) else {}
    read_only = report.get("read_only") if isinstance(report.get("read_only"), dict) else {}
    evidence = report.get("marketplace_evidence") if isinstance(report.get("marketplace_evidence"), dict) else {}
    public_list_skill_count = int(
        evidence.get("public_list_skill_count")
        if evidence.get("public_list_skill_count") is not None
        else (read_only.get("skill_count") or report.get("skill_count") or 0)
    )
    validation = marketplace_evidence.validate(report, identity=identity) if report else {
        "passed": False, "validation": "report_missing", "evidence_kind": "diagnostic"
    }
    passed = bool(validation["passed"])
    verified_public_skill_count = int(
        evidence.get("verified_public_skill_count") or (1 if passed else 0)
    )
    latest_verified_skill = (
        evidence.get("latest_verified_skill")
        if isinstance(evidence.get("latest_verified_skill"), dict)
        else {}
    )
    if (
        not latest_verified_skill
        and bool(publish.get("cross_user_verified"))
        and publish.get("skill_id_hash")
    ):
        latest_verified_skill = {
            "source": "publish_test_skill",
            "skill_id_hash": publish.get("skill_id_hash"),
        }
    return {
        "present": bool(report),
        "passed": passed,
        "site": report.get("site"),
        # `public_list_skill_count` is the current public list size. It may be 0
        # after the live smoke hides its disposable test skill. Cross-user proof
        # belongs in the verified_* fields below, not in this inventory count.
        "public_list_skill_count": public_list_skill_count,
        "skill_count": public_list_skill_count,
        "read_only_download_install_verified": bool(evidence.get("read_only_download_install_verified")),
        "publish_test_skill_verified": bool(
            evidence.get("publish_test_skill_verified") or publish.get("cross_user_verified")
        ),
        "cross_user_learning_verified": bool(
            evidence.get("cross_user_learning_verified") or report.get("cross_user_verified")
        ),
        "verified_public_skill_count": verified_public_skill_count,
        "latest_verified_skill": latest_verified_skill,
        "evidence_source": report.get("_source") or "",
        "read_only_api_ok": bool(read_only.get("api_ok")),
        "publish_ok": bool(publish.get("ok")),
        "validation": validation["validation"],
        "evidence_kind": validation.get("evidence_kind", "diagnostic"),
        "failed_checks": [
            row.get("name")
            for row in publish.get("checks") or []
            if isinstance(row, dict) and row.get("ok") is not True
        ],
        "reason": publish.get("reason") or "",
        "privacy": report.get("privacy") or "no_passwords_tokens_or_private_skill_content",
    }


def _local_operation_field_result(root: Path) -> dict[str, Any]:
    report = _read(root / "reports" / "local-operation-field-readiness.json")
    return {
        "present": bool(report),
        "passed": bool(report.get("passed") is True),
        "product_http": bool(report.get("product_http") is True),
        "sent_count": int(report.get("sent_count") or 0),
        "send_tested": bool(report.get("send_tested") is True),
        "blockers": report.get("blockers") or [],
        "warnings": report.get("warnings") or [],
        "validation": "verified" if report.get("passed") is True else (
            "report_missing" if not report else "local_operation_field_not_ready"
        ),
        "privacy": report.get("privacy") or (
            "task_ids_intents_routes_statuses_timings_only_no_prompts_no_line_content_no_paths_no_accounts"
        ),
        "evidence_kind": (
            "product_http_field_evidence" if report.get("passed") is True
            else "diagnostic_only"
        ),
        "release_gate_note": "diagnostic_subgate_not_scored_separately",
    }


def evaluate(root: Path = ROOT, *, scorecard: dict[str, Any] | None = None) -> dict[str, Any]:
    identity, identity_mismatch = _release_identity()
    reports = root / "reports"
    package = _read(reports / "production-acceptance-package.json")
    understanding = _read(reports / "understanding-baseline.json")
    stt = _read(reports / "stt-accuracy-baseline.json")
    soak = _read(reports / "standby-soak-8h.json")
    scorecard = scorecard if isinstance(scorecard, dict) else quality_metrics.scorecard()

    package_summary = package.get("summary") or {}
    installer_integrity = _installer_integrity(root)
    package_automated_ok = (
        package.get("automated_ok")
        if "automated_ok" in package
        else package.get("ok")
    )
    package_ok = bool(
        package_automated_ok is True
        and int(package_summary.get("automated_total") or 0) > 0
        and package_summary.get("automated_passed") == package_summary.get("automated_total")
        and installer_integrity.get("passed") is True
    )
    understanding_ok = bool(
        understanding.get("target_met") is True
        and float(understanding.get("case_accuracy") or 0) >= 0.90
    )
    recommended = str(stt.get("recommended_by_synthetic_baseline") or "")
    model = next((row for row in stt.get("models") or []
                  if isinstance(row, dict) and row.get("model") == recommended), {})
    stt_ok = bool(
        stt.get("ok") is True
        and float(model.get("mean_character_error_rate") or 1) <= 0.08
        and float(model.get("mean_keyword_recall") or 0) >= 0.90
        and float((model.get("latency") or {}).get("p95_ms") or 999999) <= 2500
    )
    quality_score = scorecard.get("measured_score")
    quality_ok = bool(scorecard.get("release_gate_passed") is True
                      and isinstance(quality_score, (int, float)) and quality_score >= 90)
    soak_ok = bool(
        soak.get("running") is False
        and soak.get("ok") is True
        and float(soak.get("duration_s") or 0) >= 8 * 3600
        and int(soak.get("failure_count") or 0) == 0
    )
    field_rows, field_passed = _field_results(root)
    field_ok = field_passed == len(FIELD_CHECKS)
    official_site = _official_site_result(root)
    official_site_ok = bool(official_site.get("passed"))
    skill_marketplace = _skill_marketplace_result(root)
    skill_marketplace_ok = bool(skill_marketplace.get("passed"))
    local_operation_field = _local_operation_field_result(root)
    local_operation_field_ok = bool(local_operation_field.get("passed"))

    # Evidence coverage, not a subjective product-quality claim.
    points = {
        "package_and_architecture": 15.0 if package_ok else 0.0,
        "understanding_baseline": 10.0 if understanding_ok else 0.0,
        "synthetic_stt_baseline": 10.0 if stt_ok else 0.0,
        "official_site_update": 10.0 if official_site_ok else 0.0,
        "skill_marketplace_cross_user": 10.0 if skill_marketplace_ok else 0.0,
        "live_task_and_voice_quality": (
            round(20.0 * float(quality_score) / 100.0, 2)
            if scorecard.get("evidence_ready") is True
            and isinstance(quality_score, (int, float)) else 0.0
        ),
        "local_operation_field": 5.0 if local_operation_field_ok else 0.0,
        "eight_hour_soak": 10.0 if soak_ok else 0.0,
        "physical_field_matrix": round(10.0 * field_passed / len(FIELD_CHECKS), 2),
    }
    evidence_score = round(sum(points.values()), 2)
    required = {
        "package_and_architecture": package_ok,
        "understanding_baseline": understanding_ok,
        "synthetic_stt_baseline": stt_ok,
        "official_site_update": official_site_ok,
        "skill_marketplace_cross_user": skill_marketplace_ok,
        "live_task_and_voice_quality": quality_ok,
        "local_operation_field": local_operation_field_ok,
        "eight_hour_soak": soak_ok,
        "physical_field_matrix": field_ok,
    }
    release_gate_passed = evidence_score >= 90 and all(required.values()) and not identity_mismatch
    return {
        "schema_version": 1,
        **identity,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "target_score": 90,
        "evidence_score": evidence_score,
        "release_gate_passed": release_gate_passed,
        "identity_mismatch": identity_mismatch,
        "required_gates": required,
        "points": points,
        "quality_scorecard": scorecard,
        # Which build the samples belong to, and what would throw them away. The
        # gate reported 「2/30 samples」 for months without ever saying that each
        # version bump restarted the count.
        "evidence_window": quality_session.window(),
        "installer_integrity": installer_integrity,
        "official_site": official_site,
        "skill_marketplace": skill_marketplace,
        "local_operation_field": local_operation_field,
        "soak": _soak_summary(root, soak, soak_ok=soak_ok),
        "field_checks": field_rows,
        "missing_required_gates": [name for name, passed in required.items() if not passed],
        "honesty": "offline_automation_cannot_replace_physical_field_evidence",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--enforce", action="store_true")
    args = parser.parse_args()
    report = evaluate()
    _atomic_write_json(CANONICAL_OUTPUT, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if args.enforce and not report["release_gate_passed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
