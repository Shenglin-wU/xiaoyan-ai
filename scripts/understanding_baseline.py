"""Offline UTF-8 benchmark for the single Task Understanding layer.

This evaluates classification, context carry-over, entity extraction and the
clarification gate. It never dispatches a tool or performs an external action.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent import understanding  # noqa: E402


DEFAULT_CORPUS = ROOT / "scripts" / "data" / "understanding_eval.json"
DEFAULT_REPORT = ROOT / "reports" / "understanding-baseline.json"


def percentile(values: list[float], percentile_value: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int((len(ordered) - 1) * percentile_value)))
    return round(ordered[index], 3)


def evaluate(corpus: list[dict]) -> dict:
    rows: list[dict] = []
    latencies: list[float] = []
    passed = 0
    checks = 0

    for case in corpus:
        started = time.perf_counter()
        result = understanding.understand(case["text"], context=case.get("context") or {})
        elapsed_ms = (time.perf_counter() - started) * 1000
        latencies.append(elapsed_ms)

        failures: list[str] = []
        expected = case["intent"]
        checks += 1
        if result.get("intent") != expected:
            failures.append(f"intent: expected {expected}, got {result.get('intent')}")

        checks += 1
        if bool(result.get("clarification_required")) != bool(case.get("clarify")):
            failures.append(
                "clarify: expected " + str(bool(case.get("clarify"))).lower()
                + ", got " + str(bool(result.get("clarification_required"))).lower()
            )

        for key, value in (case.get("entity") or {}).items():
            checks += 1
            if (result.get("entities") or {}).get(key) != value:
                failures.append(
                    f"entity.{key}: expected {value}, got {(result.get('entities') or {}).get(key)}"
                )

        if case.get("implicit"):
            checks += 1
            actual = (result.get("implicit_context") or {}).get("reference_type")
            if actual != case["implicit"]:
                failures.append(f"implicit: expected {case['implicit']}, got {actual}")

        if case.get("publish_level"):
            checks += 1
            if result.get("content_task_level") != case["publish_level"]:
                failures.append(
                    f"publish_level: expected {case['publish_level']}, "
                    f"got {result.get('content_task_level')}"
                )

        row_passed = not failures
        passed += int(row_passed)
        rows.append({
            "text": case["text"],
            "passed": row_passed,
            "latency_ms": round(elapsed_ms, 3),
            "actual_intent": result.get("intent"),
            "failures": failures,
        })

    case_accuracy = passed / len(corpus) if corpus else 0.0
    return {
        "schema_version": 1,
        "kind": "offline_understanding_baseline",
        "cases": len(corpus),
        "passed_cases": passed,
        "case_accuracy": round(case_accuracy, 4),
        "target_accuracy": 0.9,
        "target_met": case_accuracy >= 0.9,
        "checks": checks,
        "latency_ms": {
            "p50": round(statistics.median(latencies), 3) if latencies else 0.0,
            "p95": percentile(latencies, 0.95),
            "max": round(max(latencies), 3) if latencies else 0.0,
        },
        "note": "離線語意與上下文基準，不取代真實 LLM、工具執行或使用者驗收。",
        "failures": [row for row in rows if not row["passed"]],
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--output", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()

    corpus = json.loads(args.corpus.read_text(encoding="utf-8"))
    report = evaluate(corpus)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in (
        "cases", "passed_cases", "case_accuracy", "target_met", "latency_ms"
    )}, ensure_ascii=False, indent=2))
    if report["failures"]:
        print("failures:")
        for row in report["failures"]:
            print(f"- {row['text']}: {'; '.join(row['failures'])}")
    return 0 if report["target_met"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
