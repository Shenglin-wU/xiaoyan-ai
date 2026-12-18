"""Generate the repeatable Xiaoyan 90-point engineering baseline report.

Default mode reports current evidence honestly and always exits successfully when
the report can be generated. ``--enforce`` exits non-zero until all real-sample
release gates pass, making it suitable for a future release pipeline.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agent import brain_selector as bs  # noqa: E402
from app.runtime import quality_metrics  # noqa: E402


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * fraction) - 1))
    return round(ordered[index], 3)


def brain_baseline() -> dict:
    source = ROOT / "tests" / "data" / "brain_eval.jsonl"
    cases = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines()
             if line.strip()]
    tiers = {bs.FAST: "flash", bs.REASONING: "pro"}
    latencies = []
    misses = []
    bs.decide("warmup")
    for case in cases:
        started = time.perf_counter()
        decision = bs.decide(case["msg"])
        latencies.append((time.perf_counter() - started) * 1000)
        actual = tiers.get(decision["tier"], decision["tier"])
        if actual != case["expected"]:
            misses.append({"case_id": case.get("id", f"case-{len(misses) + 1}"),
                           "actual": actual, "expected": case["expected"]})
    correct = len(cases) - len(misses)
    return {
        "case_count": len(cases),
        "correct": correct,
        "accuracy": round(correct / len(cases), 4) if cases else None,
        "latency": {"p50_ms": round(statistics.median(latencies), 3) if latencies else None,
                    "p95_ms": _percentile(latencies, 0.95),
                    "max_ms": round(max(latencies), 3) if latencies else None},
        "misses": misses,
        "target": {"accuracy": 0.95, "p95_ms": 20},
    }


def run(output: str | Path | None = None) -> dict:
    scorecard = quality_metrics.scorecard()
    brain = brain_baseline()
    report = {
        "schema_version": 1,
        "target_score": 90,
        "scorecard": scorecard,
        "offline_brain_baseline": brain,
        "offline_brain_gate_passed": bool(
            brain["accuracy"] is not None and brain["accuracy"] >= 0.95
            and brain["latency"]["p95_ms"] is not None
            and brain["latency"]["p95_ms"] <= 20),
        "next_evidence": [] if scorecard["evidence_ready"] else [
            f"Collect real evidence for: {name}."
            for name in scorecard.get("missing_evidence") or []
        ],
        "honesty": "offline_accuracy_does_not_replace_real_machine_acceptance",
    }
    path = Path(output) if output else ROOT / "reports" / "quality_baseline.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_path"] = str(path)
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="")
    parser.add_argument("--enforce", action="store_true")
    args = parser.parse_args()
    report = run(args.output or None)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.enforce:
        return 0 if (report["scorecard"]["release_gate_passed"]
                     and report["offline_brain_gate_passed"]) else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
