"""Audit why live task/voice evidence is or is not counted for the 90-point gate.

Reads only privacy-safe telemetry fields already written by quality_metrics and
voice.latency_metrics. It never prints messages, transcripts, URLs, accounts,
file paths, audio, or tool payloads.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.runtime import quality_metrics, quality_session  # noqa: E402
from app.voice import latency_metrics  # noqa: E402


def _field(value: Any, default: str = "unknown") -> str:
    text = str(value or "").strip()
    return text or default


def _task_current(row: dict[str, Any], current_version: str) -> bool:
    del current_version
    return quality_session.matches(row)


def _voice_current(row: dict[str, Any], current_version: str) -> bool:
    del current_version
    return quality_session.matches(row)


def _voice_ambient_ignored(row: dict[str, Any]) -> bool:
    if row.get("kind") != "recognition":
        return False
    reason = _field(row.get("reason"), "").lower()
    return (
        reason in {"ambient_ignored", "background_noise", "no_speech", "no_stt_result", "silence"}
        or (
            row.get("source") == "none"
            and row.get("success") is False
            and reason in {"", "unknown"}
        )
    )


def _legacy_unversioned(row: dict[str, Any]) -> bool:
    return _field(row.get("release_version"), "").lower() in {"", "null", "none", "unknown"}


def _current_or_legacy_task_rows(rows: list[dict[str, Any]], current_version: str) -> tuple[list[dict[str, Any]], bool]:
    field_rows = [row for row in rows if row.get("field_evidence") is True]
    return [row for row in field_rows if _task_current(row, current_version)], False


def _current_or_legacy_voice_rows(rows: list[dict[str, Any]], current_version: str) -> tuple[list[dict[str, Any]], bool]:
    physical_rows = [row for row in rows if row.get("capture_mode") == "physical_mic"]
    return [row for row in physical_rows if _voice_current(row, current_version)], False


def audit() -> dict[str, Any]:
    current_version = str(quality_metrics.RELEASE_VERSION or "dev").strip() or "dev"
    task_rows = quality_metrics.events(1000)
    counted_tasks, task_using_legacy_fallback = _current_or_legacy_task_rows(task_rows, current_version)
    excluded_tasks = [row for row in task_rows if row.get("field_evidence") is not True]
    excluded_version_tasks = [
        row for row in task_rows
        if row.get("field_evidence") is True
        and row not in counted_tasks
    ]
    voice_rows = latency_metrics.events(500)
    response_rows = [row for row in voice_rows if row.get("kind") == "response"]
    counted_voice, voice_using_legacy_fallback = _current_or_legacy_voice_rows(voice_rows, current_version)
    counted_response = [row for row in counted_voice if row.get("kind") == "response"]
    excluded_voice = [row for row in voice_rows if row.get("capture_mode") != "physical_mic"]
    excluded_version_voice = [
        row for row in voice_rows
        if row.get("capture_mode") == "physical_mic"
        and row not in counted_voice
    ]
    legacy_task_count = sum(
        1 for row in counted_tasks if _legacy_unversioned(row)
    )
    legacy_voice_count = sum(
        1 for row in counted_voice if _legacy_unversioned(row)
    )
    client_modes = Counter(_field(row.get("client_mode")) for row in task_rows)
    excluded_modes = Counter(_field(row.get("client_mode")) for row in excluded_tasks)
    routes = Counter(_field(row.get("route")) for row in counted_tasks)
    intents = Counter(_field(row.get("intent")) for row in counted_tasks)
    capture_modes = Counter(_field(row.get("capture_mode")) for row in voice_rows)
    response_capture_modes = Counter(_field(row.get("capture_mode")) for row in response_rows)
    response_reasons = Counter(
        _field(row.get("reason"), "ok" if row.get("success") else "unknown")
        for row in response_rows
    )
    try:
        tts_response_diagnostic = latency_metrics.response_summary()
    except Exception as exc:  # noqa: BLE001 - diagnostics must never break audit output
        tts_response_diagnostic = {
            "response_count": 0,
            "failure_count": 0,
            "reason": f"{type(exc).__name__}",
            "privacy": "timings_and_reason_codes_only_no_text_or_audio",
        }
    missing_task_timing = sum(
        1 for row in counted_tasks
        if "total_elapsed_ms" not in (row.get("metrics") or {})
    )
    missing_voice_stt_timing = sum(
        1 for row in counted_voice
        if row.get("kind") == "recognition"
        and "speech_end_to_text_ms" not in (row.get("metrics") or {})
    )
    missing_tts_timing = sum(
        1 for row in counted_voice
        if row.get("kind") == "response"
        and "response_to_tts_ms" not in (row.get("metrics") or {})
    )
    ambient_ignored = sum(1 for row in counted_voice if _voice_ambient_ignored(row))
    suggestions = []
    if not counted_tasks:
        suggestions.append("Use a product client mode: web, fast, voice_direct, or remote_relay.")
    if excluded_modes:
        suggestions.append("Excluded task client modes: " + ", ".join(
            f"{mode}={count}" for mode, count in excluded_modes.most_common(6)
        ))
    if excluded_version_tasks or excluded_version_voice:
        suggestions.append(
            "Previous-release evidence is excluded from the current release gate: "
            f"task={len(excluded_version_tasks)}, voice={len(excluded_version_voice)}."
        )
    if not counted_voice:
        suggestions.append("Use the native desktop orb physical microphone path; synthetic/web_speech rows do not count.")
    if missing_task_timing:
        suggestions.append(f"{missing_task_timing} counted task rows are missing total_elapsed_ms.")
    if missing_voice_stt_timing:
        suggestions.append(f"{missing_voice_stt_timing} physical recognition rows are missing speech_end_to_text_ms.")
    if missing_tts_timing:
        suggestions.append(f"{missing_tts_timing} physical TTS rows are missing response_to_tts_ms.")
    if not counted_response:
        if response_rows:
            suggestions.append(
                "TTS response rows exist but none count as physical_mic; check the voice-command capture_mode wiring."
            )
        else:
            suggestions.append(
                "No TTS response rows were recorded; verify desktop spoken replies are enabled and the spoken reply actually starts."
            )
        suggestions.append(
            "Run /api/voice/diagnostics or export the runtime diagnostic bundle to inspect TTS provider, output gate, and response reasons."
        )
    return {
        "schema_version": 1,
        "release_version": current_version,
        "task_events": {
            "total": len(task_rows),
            "counted": len(counted_tasks),
            "excluded": len(excluded_tasks) + len(excluded_version_tasks),
            "excluded_previous_release": len(excluded_version_tasks),
            "legacy_unversioned_counted": legacy_task_count,
            "using_legacy_unversioned_fallback": task_using_legacy_fallback and legacy_task_count > 0,
            "client_modes": [{"client_mode": k, "count": v} for k, v in client_modes.most_common()],
            "excluded_client_modes": [
                {"client_mode": k, "count": v} for k, v in excluded_modes.most_common()
            ],
            "counted_routes": [{"route": k, "count": v} for k, v in routes.most_common()],
            "counted_intents": [{"intent": k, "count": v} for k, v in intents.most_common()],
            "missing_total_elapsed_ms": missing_task_timing,
        },
        "voice_events": {
            "total": len(voice_rows),
            "counted_physical": len(counted_voice),
            "physical_response_count": len(counted_response),
            "all_response_count": len(response_rows),
            "excluded_non_physical": len(excluded_voice) + len(excluded_version_voice),
            "excluded_previous_release": len(excluded_version_voice),
            "legacy_unversioned_counted": legacy_voice_count,
            "using_legacy_unversioned_fallback": voice_using_legacy_fallback and legacy_voice_count > 0,
            "capture_modes": [{"capture_mode": k, "count": v} for k, v in capture_modes.most_common()],
            "response_capture_modes": [
                {"capture_mode": k, "count": v} for k, v in response_capture_modes.most_common()
            ],
            "response_reasons": [
                {"reason": k, "count": v} for k, v in response_reasons.most_common()
            ],
            "ambient_ignored": ambient_ignored,
            "missing_speech_end_to_text_ms": missing_voice_stt_timing,
            "missing_response_to_tts_ms": missing_tts_timing,
            "tts_response_diagnostic": {
                "response_count": tts_response_diagnostic.get("response_count"),
                "success_count": tts_response_diagnostic.get("success_count"),
                "failure_count": tts_response_diagnostic.get("failure_count"),
                "metrics": tts_response_diagnostic.get("metrics") or {},
                "reasons": tts_response_diagnostic.get("reasons") or [],
                "capture_modes": tts_response_diagnostic.get("capture_modes") or [],
                "privacy": tts_response_diagnostic.get("privacy"),
            },
        },
        "suggestions": suggestions,
        "privacy": "counts_only_no_messages_audio_urls_accounts_paths_or_payloads",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="reports/quality-evidence-audit.json")
    args = parser.parse_args(argv)
    result = audit()
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
