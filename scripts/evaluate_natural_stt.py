"""Evaluate anonymized field transcripts against the natural zh-TW set."""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.voice.stt.evaluation import error_rates  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", required=True,
                        help="JSON object mapping case id to recognized text")
    parser.add_argument("--dataset", default="tests/fixtures/voice/taiwan_natural_50.json")
    args = parser.parse_args()
    cases = json.loads((ROOT / args.dataset).read_text(encoding="utf-8"))
    recognized = json.loads(Path(args.results).read_text(encoding="utf-8"))
    rows = []
    for case in cases:
        actual = str(recognized.get(case["id"], ""))
        rows.append({"id": case["id"], **error_rates(case["text"], actual)})
    report = {
        "case_count": len(rows),
        "completed": sum(1 for row in rows if recognized.get(row["id"])),
        "mean_cer": round(statistics.mean(row["cer"] for row in rows), 4),
        "mean_wer": round(statistics.mean(row["wer"] for row in rows), 4),
        "rows": rows,
        "evidence": "field_transcripts_only_no_audio_or_private_context",
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["completed"] == len(rows) else 2


if __name__ == "__main__":
    raise SystemExit(main())
