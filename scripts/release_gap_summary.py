"""Summarize what still blocks the 90-point formal release gate."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SCRIPTS))
LIVE_SOAK_STALE_AFTER_S = 180
LIVE_SOAK_HEALTHY_STATES = {"ready", "listening", "busy", "waiting_confirmation"}
EXPECTED_FORMAL_GATES = {
    "package_and_architecture",
    "understanding_baseline",
    "synthetic_stt_baseline",
    "official_site_update",
    "skill_marketplace_cross_user",
    "live_task_and_voice_quality",
    "local_operation_field",
    "eight_hour_soak",
    "physical_field_matrix",
}
DEFAULT_SOAK_TARGET_DURATION_S = 8 * 3600

import formal_release_gate  # noqa: E402
from app import paths  # noqa: E402
from app.runtime.release_requirements import FIELD_LABELS, FIELD_LABELS_ZH  # noqa: E402


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _sha_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").split()[0].strip().lower()
    except (OSError, IndexError):
        return ""


def _current_installer_sha(root: Path) -> str:
    installer = _read(root / "dist" / "installer-report.json")
    return str(installer.get("sha256") or "").strip().lower() or _sha_file(
        root / "dist" / "XiaoyanAI-Setup.sha256"
    )


def _formal_installer_sha(formal: dict[str, Any]) -> str:
    return str(((formal.get("installer_integrity") or {}).get("installer_sha256") or "")).strip().lower()


def current_formal_report(root: Path = ROOT) -> dict[str, Any]:
    """Return a formal-gate report that matches the current installer artifact.

    The JSON file can become stale immediately after rebuilding the installer.
    The dashboard/gap summary are operator-facing, so they must not show a mixed
    old/new SHA state. When both sides expose a SHA and they differ, recalculate
    in memory. This does not write or mutate reports.
    """
    formal = _read(root / "reports" / "formal-release-gate.json")
    current_sha = _current_installer_sha(root)
    formal_sha = _formal_installer_sha(formal)
    if current_sha and formal_sha and current_sha != formal_sha:
        refreshed = formal_release_gate.evaluate(root)
        if isinstance(refreshed, dict):
            refreshed["refreshed_from_stale_report"] = True
            refreshed["stale_report_installer_sha256"] = formal_sha
            return refreshed
    current_gates_raw = formal.get("required_gates")
    current_gates = set(current_gates_raw.keys()) if isinstance(current_gates_raw, dict) else set()
    if current_gates and not EXPECTED_FORMAL_GATES.issubset(current_gates):
        refreshed = formal_release_gate.evaluate(root)
        if isinstance(refreshed, dict):
            refreshed["refreshed_from_stale_report"] = True
            refreshed["stale_report_required_gates"] = sorted(current_gates)
            return refreshed
    return formal


def _parse_time(value: object) -> dt.datetime | None:
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed


def _latest_sample_time(report: dict[str, Any]) -> dt.datetime | None:
    samples = report.get("samples") if isinstance(report.get("samples"), list) else []
    if not samples or not isinstance(samples[-1], dict):
        return None
    return _parse_time(samples[-1].get("at"))


def _live_soak_report(root: Path) -> dict[str, Any]:
    reports_dir = root / "reports"
    candidates = [
        _read(reports_dir / "standby-soak-live-current.json"),
        _read(reports_dir / "standby-soak-8h.json"),
    ]
    candidates = [item for item in candidates if item]
    if not candidates:
        return {}
    return max(
        candidates,
        key=lambda item: _latest_sample_time(item) or dt.datetime.min,
    )


def _soak_resource_projection(resource_summary: dict[str, Any],
                              elapsed_s: float | None,
                              target_duration_s: float) -> dict[str, Any]:
    if not resource_summary or not elapsed_s or elapsed_s <= 0:
        return {"available": False, "reason": "insufficient_elapsed_or_resource_summary"}
    elapsed_h = elapsed_s / 3600.0
    target_h = target_duration_s / 3600.0 if target_duration_s > 0 else 0.0
    metrics: dict[str, Any] = {}
    for key in ("process_working_set_mb", "process_private_mb",
                "process_handle_count", "process_thread_count"):
        row = resource_summary.get(key)
        if not isinstance(row, dict):
            continue
        try:
            growth = float(row.get("growth") or 0.0)
            last = float(row.get("last") or 0.0)
        except (TypeError, ValueError):
            continue
        per_hour = growth / elapsed_h
        projected_growth = per_hour * target_h
        projected_last = last + max(0.0, projected_growth - growth)
        metrics[key] = {
            "growth": round(growth, 1),
            "growth_per_hour": round(per_hour, 2),
            "projected_growth_at_target": round(projected_growth, 1),
            "projected_last_at_target": round(projected_last, 1),
        }
    return {
        "available": bool(metrics),
        "elapsed_s": round(elapsed_s, 1),
        "target_duration_s": round(target_duration_s, 1),
        "metrics": metrics,
        "privacy": "process_resource_counts_only_no_user_data",
    }


def _live_soak_progress(root: Path) -> dict[str, Any]:
    report = _live_soak_report(root)
    samples = report.get("samples") if isinstance(report.get("samples"), list) else []
    failures = report.get("failures") if isinstance(report.get("failures"), list) else []
    started = _parse_time(report.get("started_at"))
    last = _parse_time(samples[-1].get("at")) if samples and isinstance(samples[-1], dict) else None
    elapsed_s = round((last - started).total_seconds(), 1) if started and last else None
    try:
        target_duration_s = float(report.get("target_duration_s") or DEFAULT_SOAK_TARGET_DURATION_S)
    except (TypeError, ValueError):
        target_duration_s = float(DEFAULT_SOAK_TARGET_DURATION_S)
    remaining_s = max(0.0, target_duration_s - elapsed_s) if elapsed_s is not None else None
    now = dt.datetime.now(tz=last.tzinfo) if last and last.tzinfo else dt.datetime.now()
    last_sample_age_s = round((now - last).total_seconds(), 1) if last else None
    stale = bool(last_sample_age_s is None or last_sample_age_s > LIVE_SOAK_STALE_AFTER_S)
    last_sample = samples[-1] if samples and isinstance(samples[-1], dict) else {}
    last_state = last_sample.get("service_state") if isinstance(last_sample, dict) else None
    resource_summary = report.get("resource_summary") if isinstance(report.get("resource_summary"), dict) else {}
    resource_failure_reasons = [
        str(row.get("reason") or "")
        for row in failures
        if isinstance(row, dict) and str(row.get("reason") or "").startswith("process_")
    ]
    resource_healthy_now = (
        bool(resource_summary.get("sample_count"))
        and not resource_failure_reasons
    )
    resource_projection = _soak_resource_projection(
        resource_summary, elapsed_s, target_duration_s,
    )
    healthy = bool(
        report.get("running") is True
        and not stale
        and len(failures) == 0
        and last_sample
        and last_state in LIVE_SOAK_HEALTHY_STATES
        and last_sample.get("keepalive_running") is True
        and last_sample.get("tts_available") is True
        and int(last_sample.get("supervisor_restart_count") or 0) == 0
    )
    return {
        "running": report.get("running"),
        "started_at": report.get("started_at"),
        "last_sample_at": samples[-1].get("at") if samples and isinstance(samples[-1], dict) else None,
        "last_sample_age_s": last_sample_age_s,
        "stale_after_s": LIVE_SOAK_STALE_AFTER_S,
        "stale": stale,
        "healthy_now": healthy,
        "elapsed_s": elapsed_s,
        "target_duration_s": round(target_duration_s, 1),
        "remaining_s_for_8h": round(remaining_s, 1) if remaining_s is not None else None,
        "sample_count": len(samples),
        "failure_count": len(failures),
        "last_state": last_state,
        "healthy_states": sorted(LIVE_SOAK_HEALTHY_STATES),
        "keepalive": last_sample.get("keepalive_running") if last_sample else None,
        "tts": last_sample.get("tts_available") if last_sample else None,
        "supervisor_restart_count": (
            last_sample.get("supervisor_restart_count") if last_sample else None
        ),
        "resource_healthy_now": resource_healthy_now,
        "resource_failure_reasons": resource_failure_reasons,
        "resource_summary": resource_summary,
        "resource_projection": resource_projection,
    }


def build_summary(root: Path = ROOT) -> dict[str, Any]:
    formal = current_formal_report(root)
    scorecard = formal.get("quality_scorecard") if isinstance(formal.get("quality_scorecard"), dict) else {}
    task_quality = scorecard.get("task_quality") if isinstance(scorecard.get("task_quality"), dict) else {}
    voice_quality = scorecard.get("voice_quality") if isinstance(scorecard.get("voice_quality"), dict) else {}
    sample_requirements = scorecard.get("sample_requirements") if isinstance(scorecard.get("sample_requirements"), dict) else {}
    sample_progress = scorecard.get("sample_progress") if isinstance(scorecard.get("sample_progress"), dict) else {}
    sample_gaps = {}
    for name, required in sample_requirements.items():
        try:
            need = int(required)
            have = int(sample_progress.get(name) or 0)
        except (TypeError, ValueError):
            continue
        if have < need:
            sample_gaps[name] = {"have": have, "need": need, "missing": need - have}
    field_checks = formal.get("field_checks") if isinstance(formal.get("field_checks"), list) else []
    missing_field = []
    for row in field_checks:
        if not isinstance(row, dict) or row.get("passed") is True:
            continue
        check_id = str(row.get("name") or "")
        missing_field.append({
            "check_id": check_id,
            "label": FIELD_LABELS.get(check_id, check_id),
            "label_zh": FIELD_LABELS_ZH.get(check_id, FIELD_LABELS.get(check_id, check_id)),
            "validation": row.get("validation") or "missing",
        })
    return {
        "schema_version": 1,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "target_score": formal.get("target_score", 90),
        "evidence_score": formal.get("evidence_score"),
        "release_gate_passed": formal.get("release_gate_passed"),
        "installer_integrity": formal.get("installer_integrity") or {},
        "missing_required_gates": formal.get("missing_required_gates") or [],
        "quality_sample_gaps": sample_gaps,
        "quality_diagnostics": _quality_diagnostics(task_quality, voice_quality),
        "voice_runtime_diagnostics": _voice_runtime_diagnostics(root, voice_quality),
        "local_operation_field": formal.get("local_operation_field") or {},
        "missing_field_checks": missing_field,
        "live_soak": _live_soak_progress(root),
        "next_actions": _next_actions(formal, sample_gaps, missing_field,
                                      task_quality, voice_quality),
    }


def _quality_diagnostics(task_quality: dict[str, Any],
                         voice_quality: dict[str, Any]) -> dict[str, Any]:
    total_latency = ((task_quality.get("timings") or {}).get("total_elapsed_ms") or {})
    tts_latency = ((voice_quality.get("metrics") or {}).get("response_to_tts_ms") or {})
    physical_event_count = int(voice_quality.get("event_count") or 0)
    formal_recognition_count = int(voice_quality.get("recognition_count") or 0)
    ambient_ignored_count = int(voice_quality.get("ambient_ignored_count") or 0)
    tts_samples = int(tts_latency.get("samples") or 0)
    return {
        "task_using_legacy_unversioned_fallback": bool(
            task_quality.get("using_legacy_unversioned_fallback")
        ),
        "task_legacy_unversioned_events": int(task_quality.get("legacy_unversioned_events") or 0),
        "task_total_p95_ms": total_latency.get("p95_ms"),
        "task_total_latency_samples": int(total_latency.get("samples") or 0),
        "voice_using_legacy_unversioned_fallback": bool(
            voice_quality.get("using_legacy_unversioned_fallback")
        ),
        "voice_legacy_unversioned_events": int(voice_quality.get("legacy_unversioned_events") or 0),
        "voice_physical_event_count": physical_event_count,
        "voice_recognition_count": formal_recognition_count,
        "voice_ambient_ignored_count": ambient_ignored_count,
        "voice_recognition_failures": int(voice_quality.get("recognition_failures") or 0),
        "tts_start_latency_samples": tts_samples,
        "voice_sample_note": (
            "physical_mic ambient/no-speech events are excluded from formal recognition count"
            if ambient_ignored_count
            else ""
        ),
    }


def _latest_diagnostic_bundle(root: Path) -> dict[str, Any]:
    candidates: list[Path] = []
    for folder in (root / "reports", paths.LOGS_PATH):
        try:
            candidates.extend(folder.glob("xiaoyan_diagnostic_bundle_*.json"))
        except OSError:
            continue
    if not candidates:
        return {}
    latest = max(candidates, key=lambda item: item.stat().st_mtime)
    bundle = _read(latest)
    if bundle:
        bundle["_source"] = str(latest)
    return bundle


def _voice_runtime_diagnostics(root: Path, voice_quality: dict[str, Any]) -> dict[str, Any]:
    bundle = _latest_diagnostic_bundle(root)
    tts = bundle.get("tts") if isinstance(bundle.get("tts"), dict) else {}
    metrics = voice_quality.get("metrics") if isinstance(voice_quality.get("metrics"), dict) else {}
    tts_latency = metrics.get("response_to_tts_ms") if isinstance(metrics.get("response_to_tts_ms"), dict) else {}
    tts_samples = int(tts_latency.get("samples") or 0)
    return {
        "physical_mic_event_count": int(voice_quality.get("event_count") or 0),
        "formal_recognition_count": int(voice_quality.get("recognition_count") or 0),
        "ambient_ignored_count": int(voice_quality.get("ambient_ignored_count") or 0),
        "tts_available": tts.get("available"),
        "tts_selected": tts.get("selected"),
        "voice_output_enabled": tts.get("output_enabled"),
        "tts_start_latency_samples": tts_samples,
        "missing_physical_tts_start_samples": tts_samples == 0,
        "diagnostic_hint": (
            "tts_engine_available_but_no_physical_reply_start_evidence"
            if tts.get("available") is True and tts_samples == 0
            else ""
        ),
        "diagnostic_bundle": bundle.get("_source", ""),
        "privacy": "provider_and_counts_only_no_text_no_audio",
    }


def _next_actions(formal: dict[str, Any], sample_gaps: dict[str, Any],
                  missing_field: list[dict[str, Any]],
                  task_quality: dict[str, Any] | None = None,
                  voice_quality: dict[str, Any] | None = None) -> list[str]:
    actions = []
    missing = set(formal.get("missing_required_gates") or [])
    if "eight_hour_soak" in missing:
        actions.append("讓目前待機測試跑滿 8 小時；完成後執行 scripts/auto_promote_standby_soak.py --once。")
    if "live_task_and_voice_quality" in missing or sample_gaps:
        actions.append("收集真實產品任務與實體麥克風語音樣本；benchmark、測試、CI、acceptance 事件不算正式實機證據。")
    task_quality = task_quality or {}
    voice_quality = voice_quality or {}
    quality_incomplete = "live_task_and_voice_quality" in missing or bool(sample_gaps)
    if quality_incomplete and task_quality.get("using_legacy_unversioned_fallback"):
        actions.append("請用重建後的 installer/runtime 重新啟動並收集新版任務樣本；目前 P95 仍受舊版未標版本資料影響。")
    tts_latency = ((voice_quality.get("metrics") or {}).get("response_to_tts_ms") or {})
    if quality_incomplete and int(tts_latency.get("samples") or 0) == 0:
        actions.append("實體語音測試時請確認小言語音回覆已開啟且真的開始朗讀；目前尚未計入 TTS 開始延遲樣本。")
    if "physical_field_matrix" in missing or missing_field:
        actions.append("對每個缺少的實體 Windows 驗收項目執行 record_field_acceptance.py，並把 reports/field-evidence-records 複製回主要開發機。")
    local_operation = formal.get("local_operation_field") if isinstance(formal.get("local_operation_field"), dict) else {}
    if "local_operation_field" in missing or (local_operation and local_operation.get("passed") is not True):
        blockers = [str(item) for item in (local_operation.get("blockers") or [])]
        if any(item.endswith(":task-34") or item.endswith(":task-35") for item in blockers):
            actions.append(
                "準備一次性 LINE 測試聊天室，然後收集讀取/草稿證據："
                "python scripts/local_operation_field_session.py --operator-confirm "
                "--i-understand-line-visible --task-id task-34 --task-id task-35"
            )
        else:
            actions.append(
                "收集聚焦的本機/LINE product HTTP 證據："
                "scripts/local_operation_field_session.py --operator-confirm。"
            )
        if "line_send_not_tested_optional_high_risk" in (local_operation.get("warnings") or []):
            actions.append(
                "選用 LINE 送出證據只能在一次性測試聊天室收集，並加上 "
                "--include-send --i-understand-line-send。"
            )
    if not actions:
        actions.append("所有正式證據類別都已具備；發布前請重跑 formal_release_gate.py --enforce。")
    return actions


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    summary = build_summary(ROOT)
    encoded = json.dumps(summary, ensure_ascii=False, indent=2)
    output = Path(args.output) if args.output else ROOT / "reports" / "release-gap-summary.json"
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(encoded, encoding="utf-8")
    print(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
