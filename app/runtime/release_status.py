"""Privacy-safe release readiness summary for runtime diagnostics.

This module reads only local operator reports under ``reports/`` and exposes a
compact status for the desktop orb, diagnostics, and support reports.  It does
not inspect conversations, browser history, cookies, credentials, audio, or
user files.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app import RELEASE_VERSION, paths


REPORTS_DIR = paths.PROJECT_ROOT / "reports"


def read_json_dict(path: Path) -> dict[str, Any]:
    """A JSON object from disk, or {} for missing / unreadable / not-an-object.
    The one copy, shared by the other status modules."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, UnicodeDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


_read_json = read_json_dict


def _as_bool(value: Any) -> bool:
    return value is True


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _safe_list(value: Any, *, limit: int = 12) -> list[Any]:
    return list(value or [])[:limit] if isinstance(value, list) else []


def _voice_summary(voice: dict[str, Any]) -> dict[str, Any]:
    recognition = voice.get("recognition") if isinstance(voice.get("recognition"), dict) else {}
    tts = voice.get("tts") if isinstance(voice.get("tts"), dict) else {}
    return {
        "passed": _as_bool(voice.get("passed")),
        "blockers": _safe_list(voice.get("blockers")),
        "warnings": _safe_list(voice.get("warnings")),
        "next_actions": _safe_list(voice.get("next_actions"), limit=8),
        "recognition": {
            "count": _as_int(recognition.get("count")),
            "required": _as_int(recognition.get("required")),
            "failure_rate": recognition.get("failure_rate"),
            "speech_end_to_text_p95_ms": recognition.get("speech_end_to_text_p95_ms"),
        },
        "tts": {
            "physical_start_samples": _as_int(tts.get("physical_start_samples")),
            "required": _as_int(tts.get("required")),
            "physical_response_count": _as_int(tts.get("physical_response_count")),
            "physical_missing_tts_start_count": _as_int(
                tts.get("physical_missing_tts_start_count")
            ),
            "response_to_tts_p95_ms": tts.get("response_to_tts_p95_ms"),
            "diagnostic_capture_modes": _safe_list(tts.get("diagnostic_capture_modes"), limit=8),
        },
        "privacy": voice.get("privacy")
        or "counts_timings_modes_and_reason_codes_only_no_audio_no_transcripts_no_accounts_no_paths",
    }


def _field_summary(field: dict[str, Any], formal: dict[str, Any]) -> dict[str, Any]:
    checks = _safe_list(field.get("checks"), limit=20)
    if not checks and isinstance(field.get("missing_checks"), list):
        checks = _safe_list(field.get("missing_checks"), limit=20)
    if not checks and isinstance(formal.get("field_checks"), list):
        checks = _safe_list(formal.get("field_checks"), limit=20)
    missing = [
        {
            "check_id": str((row or {}).get("check_id") or (row or {}).get("name") or ""),
            "label": str((row or {}).get("label") or ""),
            "validation": str((row or {}).get("validation") or ""),
            "record_count": _as_int((row or {}).get("record_count")),
        }
        for row in checks
        if isinstance(row, dict) and row.get("passed") is not True
    ]
    return {
        "all_passed": _as_bool(field.get("all_passed")),
        "passed_count": _as_int(field.get("passed_count")),
        "total_count": _as_int(field.get("total_count")),
        "missing_count": _as_int(field.get("missing_count")),
        "missing_checks": missing,
        "installer_present": _as_bool(field.get("installer_present")),
        "installer_sha256_present": bool(str(field.get("installer_sha256") or "")),
        "privacy": "check_ids_counts_validation_only_no_user_data",
    }


def _beta_summary(beta: dict[str, Any]) -> dict[str, Any]:
    return {
        "beta_ready": _as_bool(beta.get("beta_ready")),
        "production_ready": _as_bool(beta.get("production_ready")),
        "recommended_label": str(beta.get("recommended_label") or ""),
        "allowed_scope": str(beta.get("allowed_scope") or ""),
        "not_production_reasons": _safe_list(beta.get("not_production_reasons")),
        "privacy": beta.get("privacy")
        or "public_release_metadata_and_gate_booleans_only_no_tokens_no_passwords_no_user_data",
    }


def _formal_summary(formal: dict[str, Any]) -> dict[str, Any]:
    required = formal.get("required_gates") if isinstance(formal.get("required_gates"), dict) else {}
    points = formal.get("points") if isinstance(formal.get("points"), dict) else {}
    return {
        "release_gate_passed": _as_bool(formal.get("release_gate_passed")),
        "target_score": formal.get("target_score", 90),
        "evidence_score": formal.get("evidence_score"),
        "missing_required_gates": _safe_list(formal.get("missing_required_gates")),
        "required_gates": {str(k): bool(v) for k, v in required.items()},
        "points": {str(k): v for k, v in points.items()},
        "generated_at": formal.get("generated_at"),
    }


def _next_actions(formal: dict[str, Any], voice: dict[str, Any],
                  field: dict[str, Any], beta: dict[str, Any]) -> list[str]:
    actions: list[str] = []
    missing = set(_safe_list(formal.get("missing_required_gates")))
    if "live_task_and_voice_quality" in missing:
        actions.extend(_safe_list(voice.get("next_actions"), limit=4))
        if not actions:
            actions.append("Collect real desktop-orb microphone STT and TTS start samples.")
    if "physical_field_matrix" in missing:
        for row in _safe_list(field.get("missing_checks"), limit=4):
            if isinstance(row, dict):
                check_id = row.get("check_id") or row.get("name")
                if check_id:
                    actions.append(f"Record field acceptance evidence for {check_id}.")
    if beta.get("beta_ready") is True and formal.get("release_gate_passed") is not True:
        actions.append("Keep the site labeled as limited beta; do not claim production readiness yet.")
    if not actions and formal.get("release_gate_passed") is True:
        actions.append("Formal release evidence is complete; run formal_release_gate.py --enforce before publishing.")
    return actions[:10]


def summary(*, reports_dir: Path | None = None) -> dict[str, Any]:
    root = reports_dir or REPORTS_DIR
    formal = _read_json(root / "formal-release-gate.json")
    voice = _read_json(root / "voice-evidence-preflight.json")
    field = _read_json(root / "field-acceptance-status.json")
    beta = _read_json(root / "beta-online-readiness.json")
    formal_out = _formal_summary(formal)
    voice_out = _voice_summary(voice)
    field_out = _field_summary(field, formal)
    beta_out = _beta_summary(beta)
    return {
        "schema_version": 1,
        "release_version": RELEASE_VERSION,
        "formal": formal_out,
        "beta": beta_out,
        "voice": voice_out,
        "field_acceptance": field_out,
        "next_actions": _next_actions(formal, voice, field, beta),
        "report_presence": {
            "formal_release_gate": bool(formal),
            "voice_evidence_preflight": bool(voice),
            "field_acceptance_status": bool(field),
            "beta_online_readiness": bool(beta),
        },
        "privacy": "release_gate_booleans_counts_timings_and_reason_codes_only_no_tokens_no_passwords_no_user_content",
    }
