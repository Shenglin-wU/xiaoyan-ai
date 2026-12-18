"""Inspect field quality evidence readiness without changing runtime state."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from app.runtime import quality_metrics  # noqa: E402
import voice_evidence_preflight  # noqa: E402


def _field(name: str, progress: dict[str, Any], requirements: dict[str, Any]) -> dict[str, Any]:
    try:
        have = int(progress.get(name) or 0)
        need = int(requirements.get(name) or 0)
    except (TypeError, ValueError):
        have = 0
        need = 0
    return {
        "name": name,
        "have": have,
        "need": need,
        "missing": max(0, need - have),
        "passed": have >= need,
    }


def _voice_diagnostics(scorecard: dict[str, Any],
                       voice_preflight: dict[str, Any]) -> dict[str, Any]:
    voice = scorecard.get("voice_quality") if isinstance(scorecard.get("voice_quality"), dict) else {}
    preflight_tts = voice_preflight.get("tts") if isinstance(voice_preflight.get("tts"), dict) else {}
    return {
        "physical_mic_event_count": int(voice.get("event_count") or 0),
        "formal_recognition_count": int(voice.get("recognition_count") or 0),
        "ambient_ignored_count": int(voice.get("ambient_ignored_count") or 0),
        "recognition_failure_count": int(voice.get("recognition_failures") or 0),
        "formal_tts_start_samples": int(
            (((voice.get("metrics") or {}).get("response_to_tts_ms") or {}).get("samples") or 0)
        ),
        "all_mode_tts_response_count": int(preflight_tts.get("diagnostic_response_count_all_modes") or 0),
        "tts_capture_modes": preflight_tts.get("diagnostic_capture_modes") or [],
        "note": (
            "physical_mic ambient/no-speech events are excluded from formal recognition count; "
            "formal TTS samples require the physical_mic reply path."
        ),
        "privacy": "counts_modes_and_reason_codes_only_no_audio_no_transcripts_no_accounts_no_paths",
    }


def readiness(*, scorecard: dict[str, Any] | None = None,
              voice_preflight: dict[str, Any] | None = None) -> dict[str, Any]:
    scorecard = scorecard if isinstance(scorecard, dict) else quality_metrics.scorecard()
    voice_preflight = (
        voice_preflight if isinstance(voice_preflight, dict)
        else voice_evidence_preflight.build_report()
    )
    requirements = scorecard.get("sample_requirements") or {}
    progress = scorecard.get("sample_progress") or {}
    sample_checks = [
        _field(name, progress, requirements)
        for name in (
            "task_turns",
            "distinct_intents",
            "distinct_routes",
            "task_total_latency_samples",
            "executed_tool_actions",
            "voice_recognitions",
            "voice_stt_latency_samples",
            "tts_start_latency_samples",
        )
    ]
    gate_checks = []
    for gate in scorecard.get("gates") or []:
        if not isinstance(gate, dict):
            continue
        gate_checks.append({
            "name": gate.get("name"),
            "value": gate.get("value"),
            "target": gate.get("target"),
            "direction": gate.get("direction"),
            "evidence_ready": gate.get("evidence_ready"),
            "passed": gate.get("passed"),
        })
    return {
        "schema_version": 1,
        "target_score": scorecard.get("target_score", 90),
        "measured_score": scorecard.get("measured_score"),
        "evidence_ready": scorecard.get("evidence_ready"),
        "release_gate_passed": scorecard.get("release_gate_passed"),
        "sample_checks": sample_checks,
        "gate_checks": gate_checks,
        "voice_evidence_preflight": {
            "passed": voice_preflight.get("passed"),
            "blockers": voice_preflight.get("blockers") or [],
            "warnings": voice_preflight.get("warnings") or [],
            "recognition": voice_preflight.get("recognition") or {},
            "tts": voice_preflight.get("tts") or {},
            "next_actions": voice_preflight.get("next_actions") or [],
            "privacy": voice_preflight.get("privacy"),
        },
        "voice_diagnostics": _voice_diagnostics(scorecard, voice_preflight),
        "missing_samples": [row for row in sample_checks if not row["passed"]],
        "privacy": "summary_only_no_messages_audio_urls_accounts_or_paths",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="")
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="write the report and return 0 even when the quality gate is not passed",
    )
    args = parser.parse_args()
    result = readiness()
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    output = Path(args.output) if args.output else ROOT / "reports" / "field-quality-readiness.json"
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(encoded, encoding="utf-8")
    print(encoded)
    if args.report_only:
        return 0
    return 0 if result["release_gate_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
