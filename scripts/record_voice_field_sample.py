"""Record one privacy-safe physical microphone voice field sample.

Example:
  python scripts/record_voice_field_sample.py --confirm-physical-mic \
    --recognized pass --speech-end-to-text-ms 1200 --response-to-tts-ms 430
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from app.runtime import voice_field_samples  # noqa: E402


def _refresh_reports() -> dict[str, bool]:
    import field_quality_readiness  # noqa: E402
    import goal_acceptance_matrix  # noqa: E402
    import voice_evidence_preflight  # noqa: E402

    reports = ROOT / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    voice = voice_evidence_preflight.build_report()
    (reports / "voice-evidence-preflight.json").write_text(
        json.dumps(voice, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    field = field_quality_readiness.readiness(voice_preflight=voice)
    (reports / "field-quality-readiness.json").write_text(
        json.dumps(field, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    matrix = goal_acceptance_matrix.build(ROOT)
    (reports / "goal-acceptance-matrix.json").write_text(
        json.dumps(matrix, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    goal_acceptance_matrix.write_markdown(
        matrix,
        reports / "goal-acceptance-matrix.md",
    )
    return {
        "voice_evidence_preflight": bool(voice),
        "field_quality_readiness": bool(field),
        "goal_acceptance_matrix": bool(matrix),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-physical-mic", action="store_true")
    parser.add_argument("--recognized", choices=("pass", "fail"), required=True)
    parser.add_argument("--speech-end-to-text-ms", type=float, required=True)
    parser.add_argument("--response-to-tts-ms", type=float)
    parser.add_argument("--text-to-response-ms", type=float)
    parser.add_argument("--recognition-reason", default="ok")
    parser.add_argument("--response-reason", default="ok")
    parser.add_argument("--response-failed", action="store_true")
    parser.add_argument("--refresh-reports", action="store_true")
    args = parser.parse_args(argv)

    try:
        result = voice_field_samples.record_physical_voice_sample(
            recognition_success=args.recognized == "pass",
            speech_end_to_text_ms=args.speech_end_to_text_ms,
            response_to_tts_ms=args.response_to_tts_ms,
            text_to_response_ms=args.text_to_response_ms,
            recognition_reason=args.recognition_reason,
            response_success=not args.response_failed,
            response_reason=args.response_reason,
            confirm_physical_mic=args.confirm_physical_mic,
        )
    except ValueError as exc:
        print(json.dumps({
            "recorded": False,
            "error": str(exc),
            "hint": "Add --confirm-physical-mic only after a real desktop-orb microphone test.",
        }, ensure_ascii=False, indent=2))
        return 2

    if args.refresh_reports:
        result["refreshed_reports"] = _refresh_reports()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
