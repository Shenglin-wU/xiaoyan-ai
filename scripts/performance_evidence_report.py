"""Build a privacy-safe latency report for the active quality session."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import quality_metrics, quality_session
from app.voice import latency_metrics


def _number(value: Any) -> float | None:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * fraction) - 1))
    return round(ordered[index], 1)


def _stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    values = [_number((row.get("metrics") or {}).get("total_elapsed_ms")) for row in rows]
    values = [value for value in values if value is not None]
    return {
        "samples": len(values),
        "p50_ms": round(statistics.median(values), 1) if values else None,
        "p95_ms": _percentile(values, 0.95),
        "max_ms": round(max(values), 1) if values else None,
    }


def _value_stats(values: list[float]) -> dict[str, Any]:
    clean = [value for value in values if value is not None and value >= 0]
    return {
        "samples": len(clean),
        "p50_ms": round(statistics.median(clean), 1) if clean else None,
        "p95_ms": _percentile(clean, 0.95),
        "max_ms": round(max(clean), 1) if clean else None,
    }


def _phase_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    buckets: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        metrics = row.get("metrics") or {}
        accepted = _number(metrics.get("request_accepted_ms"))
        understood = _number(metrics.get("intent_understood_ms"))
        selected = _number(metrics.get("route_selected_ms"))
        first_text = _number(metrics.get("response_first_text_ms"))
        first_action = _number(metrics.get("time_to_first_action_ms"))
        if accepted is not None and selected is not None:
            buckets["route_classification"].append(max(0.0, selected - accepted))
        if accepted is not None and understood is not None:
            buckets["understanding"].append(max(0.0, understood - accepted))
        if accepted is not None and first_text is not None:
            buckets["first_visible_content"].append(max(0.0, first_text - accepted))
        if accepted is not None and first_action is not None:
            buckets["first_action"].append(max(0.0, first_action - accepted))
        for public, internal in (
            ("provider", "provider_latency_ms"),
            ("tool", "tool_latency_ms"),
            ("verification", "verification_latency_ms"),
            ("complete_task", "total_elapsed_ms"),
        ):
            value = _number(metrics.get(internal))
            if value is not None:
                buckets[public].append(value)
    return {name: _value_stats(values) for name, values in buckets.items()}


def _groups(rows: list[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        values = row.get(field)
        if not isinstance(values, list):
            values = [values or "unknown"]
        for value in values or ["none"]:
            grouped[str(value)].append(row)
    return [
        {field: key, **_stats(items)}
        for key, items in sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0]))
    ]


def _attribution(row: dict[str, Any]) -> dict[str, Any]:
    metrics = row.get("metrics") or {}
    tools = row.get("tools") or []
    candidates = {
        "Provider": _number(metrics.get("provider_latency_ms")) or 0,
        "Agent planning": (_number(metrics.get("planning_latency_ms")) or 0)
        + (_number(metrics.get("understanding_latency_ms")) or 0)
        + (_number(metrics.get("strategy_selection_ms")) or 0),
        "Tool execution": _number(metrics.get("tool_latency_ms")) or 0,
        "Verification": _number(metrics.get("verification_latency_ms")) or 0,
        "STT": _number(metrics.get("speech_end_to_text_ms")) or 0,
        "TTS": _number(metrics.get("response_to_tts_ms")) or 0,
    }
    if any(str(tool).startswith(("browser_", "desktop_")) for tool in tools):
        candidates["Browser/UIA"] = candidates.pop("Tool execution")
    error = str(row.get("error_type") or "")
    if "timeout" in error:
        candidates["Network timeout"] = max(candidates.get("Provider", 0), 1)
    cause, elapsed = max(candidates.items(), key=lambda item: item[1])
    return {"dominant_phase": cause if elapsed else "unattributed", "dominant_ms": round(elapsed, 1)}


def _slow_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    top = sorted(
        rows,
        key=lambda row: _number((row.get("metrics") or {}).get("total_elapsed_ms")) or -1,
        reverse=True,
    )[:10]
    return [
        {
            "event_id": str(row.get("event_id") or f"row-{index + 1}"),
            "intent": row.get("intent"),
            "route": row.get("route"),
            "provider": row.get("provider"),
            "tools": row.get("tools") or [],
            "success": bool(row.get("success")),
            "error_type": row.get("error_type"),
            "total_elapsed_ms": (row.get("metrics") or {}).get("total_elapsed_ms"),
            "milestones": {
                key: value for key, value in (row.get("metrics") or {}).items()
                if key.endswith("_ms")
            },
            **_attribution(row),
        }
        for index, row in enumerate(top)
    ]


def build_report() -> dict[str, Any]:
    session = quality_session.current(create=False)
    all_rows = quality_metrics.events(1000)
    current = [dict(row) for row in all_rows if quality_session.matches(row, session)]
    tts_by_request: dict[str, float] = {}
    for row in latency_metrics.events(500):
        if row.get("kind") != "response" or not quality_session.matches(row, session):
            continue
        request_key = str(row.get("request_correlation_id") or "")
        value = _number((row.get("metrics") or {}).get("response_to_tts_ms"))
        if request_key and value is not None:
            tts_by_request[request_key] = min(value, tts_by_request.get(request_key, value))
    for row in current:
        request_key = str(row.get("request_correlation_id") or "")
        if request_key in tts_by_request:
            metrics = dict(row.get("metrics") or {})
            metrics["response_to_tts_ms"] = tts_by_request[request_key]
            first_text = _number(metrics.get("response_first_text_ms")) or 0
            metrics["tts_first_audio_ms"] = round(first_text + tts_by_request[request_key], 1)
            row["metrics"] = metrics
    field_rows = [row for row in current if row.get("field_evidence") is True]
    legacy = [row for row in all_rows if row not in current]
    legacy_field = [row for row in legacy if row.get("field_evidence") is True]
    return {
        "release_version": str((session or {}).get("release_version") or ""),
        "git_commit": str((session or {}).get("git_commit") or ""),
        "quality_session_id": str((session or {}).get("quality_session_id") or ""),
        "current_session": _stats(field_rows),
        "current_session_phase_latency": _phase_stats(field_rows),
        "current_session_failure_rate": (
            round(sum(not bool(row.get("success")) for row in field_rows) / len(field_rows), 4)
            if field_rows else None
        ),
        "legacy_diagnostic_baseline": _stats(legacy_field),
        "legacy_rows_excluded_from_formal_score": len(legacy),
        "groups": {
            field: _groups(field_rows, field)
            for field in ("intent", "route", "provider", "tools", "execution_kind", "success")
        },
        "slowest_10": _slow_rows(field_rows),
        "legacy_slowest_10_diagnostic_only": _slow_rows(legacy_field),
        "formal_score": quality_metrics.scorecard(),
        "honesty": "legacy_data_is_diagnostic_only_and_never_counts_toward_current_score",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = build_report()
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
