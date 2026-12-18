"""Run privacy-safe text latency scenarios through the real local chat API.

This is diagnostic benchmark evidence, not physical field evidence. The report
stores scenario ids and coarse labels only; prompts and response content are
never written.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import subprocess
import time
import urllib.request
import uuid
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app import RELEASE_VERSION
from app.agent import progress
from app.runtime import quality_session
DEFAULT_ENDPOINT = "http://127.0.0.1:8811/api/chat"
DEFAULT_OUTPUT = ROOT / "reports" / "text-performance-session.json"

SCENARIOS = [
    ("time-01", "time", "direct_local", "現在幾點？"),
    ("time-02", "time", "direct_local", "請告訴我現在時間"),
    ("time-03", "time", "direct_local", "台灣現在幾點"),
    ("time-04", "time", "direct_local", "現在的時間"),
    ("date-01", "date", "direct_local", "今天幾月幾日？"),
    ("date-02", "date", "direct_local", "今天星期幾？"),
    ("date-03", "date", "direct_local", "請告訴我今天日期"),
    ("date-04", "date", "direct_local", "今天是幾號"),
    ("weather-01", "weather", "direct_weather", "楊梅今天天氣如何？"),
    ("weather-02", "weather", "direct_weather", "台北今天會下雨嗎？"),
    ("weather-03", "weather", "direct_weather", "桃園明天天氣如何？"),
    ("weather-04", "weather", "direct_weather", "新竹今天氣溫多少？"),
    ("search-01", "research", "fast_web_search", "搜尋今天台灣科技新聞"),
    ("search-02", "research", "fast_web_search", "查詢今天台灣房市新聞"),
    ("search-03", "research", "fast_web_search", "搜尋最新人工智慧新聞"),
    ("search-04", "research", "fast_web_search", "查詢今天台灣財經新聞"),
    ("chat-01", "chat_or_unknown", "provider_text", "你好"),
    ("chat-02", "chat_or_unknown", "provider_text", "早安"),
    ("chat-03", "chat_or_unknown", "provider_text", "你有聽到我說話嗎？"),
    ("chat-04", "chat_or_unknown", "provider_text", "請用一句話介紹你自己"),
    ("chat-05", "chat_or_unknown", "provider_text", "今天過得如何？"),
    ("open-01", "open_result", "deterministic_tool", "打開 Google"),
    ("open-02", "open_result", "deterministic_tool", "打開 YouTube"),
    ("open-03", "open_result", "deterministic_tool", "開啟 Facebook"),
    ("open-04", "open_result", "deterministic_tool", "打開 Gmail"),
    ("media-01", "play_media", "deterministic_tool", "打開 YouTube 播放輕音樂"),
    ("media-02", "play_media", "deterministic_tool", "打開 YouTube 播放爵士音樂"),
    ("media-03", "play_media", "deterministic_tool", "打開 YouTube 播放鋼琴音樂"),
    ("media-04", "play_media", "deterministic_tool", "打開 YouTube 播放工作音樂"),
    ("status-01", "runtime_status", "direct_local", "檢查小言版本"),
]


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * fraction) - 1))
    return round(ordered[index], 1)


def _stats(values: list[float]) -> dict[str, Any]:
    return {"samples": len(values),
            "p50_ms": round(statistics.median(values), 1) if values else None,
            "p95_ms": _percentile(values, 0.95),
            "max_ms": round(max(values), 1) if values else None}


def _stage_latencies(metrics: dict[str, Any]) -> dict[str, float]:
    milestones = metrics.get("milestones_ms") or {}

    def delta(end: str, start: str) -> float | None:
        a, b = milestones.get(end), milestones.get(start)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a >= b:
            return round(float(a - b), 1)
        return None

    pairs = {
        "route_classification_ms": ("route_selected", "input_received"),
        "provider_ms": ("provider_first_token", "provider_started"),
        "tool_ms": ("tool_completed", "tool_started"),
        "verification_ms": ("verification_completed", "tool_completed"),
        "task_total_ms": ("task_completed", "input_received"),
    }
    return {
        name: value
        for name, (end, start) in pairs.items()
        if (value := delta(end, start)) is not None
    }


def _task_elapsed(row: dict[str, Any]) -> float:
    """Return end-to-end user-visible latency, never an inner loop subtotal."""
    milestone_total = (row.get("stage_latencies") or {}).get("task_total_ms")
    if isinstance(milestone_total, (int, float)):
        return float(milestone_total)
    wall_elapsed = row.get("wall_elapsed_ms")
    if isinstance(wall_elapsed, (int, float)):
        return float(wall_elapsed)
    inner_total = (row.get("metrics") or {}).get("total_elapsed_ms")
    return float(inner_total) if isinstance(inner_total, (int, float)) else 0.0


def _post(endpoint: str, prompt: str, conversation: str, timeout: float) -> dict:
    payload = json.dumps({
        "message": prompt,
        "conversation_id": conversation,
        "client_mode": "benchmark",
        "source": "local",
        "request_id": uuid.uuid4().hex,
    }, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(endpoint, data=payload, method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        value = json.loads(response.read().decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("chat response is not an object")
    return value


def _git_state() -> dict[str, Any]:
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
                                capture_output=True, text=True, check=True).stdout.strip())
    return {"git_commit": sha, "dirty_worktree": dirty}


def run(endpoint: str, output: Path, timeout: float) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    session = f"text-perf-{time.strftime('%Y%m%d-%H%M%S')}"
    evidence_identity = quality_session.event_identity(create=False)
    for scenario_id, intent, expected_route, prompt in SCENARIOS:
        started = time.perf_counter()
        row: dict[str, Any] = {"scenario_id": scenario_id, "intent": intent,
                               "expected_route": expected_route}
        try:
            result = _post(endpoint, prompt, f"{session}-{scenario_id}", timeout)
            meta = result.get("meta") or {}
            metrics = result.get("metrics") or {}
            steps = result.get("steps") or []
            tools = sorted({str(step.get("tool")) for step in steps
                            if isinstance(step, dict) and step.get("tool")})
            route = str(meta.get("route") or "")
            if not route:
                route = ("tool_loop" if meta.get("tool_loop") is not False
                         else ("deterministic_tool" if tools else "direct_local"))
            row.update({
                "success": result.get("status") == progress.DONE,
                "status": str(result.get("status") or "unknown")[:40],
                "route": route[:60],
                "provider": str(meta.get("provider") or "none")[:40],
                "complexity": str((meta.get("task_complexity") or {}).get("level")
                                  or "unknown")[:40],
                "tools": tools[:12],
                "metrics": {key: value for key, value in metrics.items()
                            if str(key).endswith("_ms") and isinstance(value, (int, float))},
            })
            row["stage_latencies"] = _stage_latencies(metrics)
        except Exception as exc:  # noqa: BLE001 - diagnostic row must survive one failure
            row.update({"success": False, "status": "request_failed",
                        "error_type": type(exc).__name__})
        row["wall_elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        rows.append(row)

    grouped: dict[str, dict[str, list[tuple[float, bool]]]] = {
        key: defaultdict(list)
        for key in ("intent", "route", "provider", "tool", "complexity", "outcome")
    }
    for row in rows:
        elapsed = _task_elapsed(row)
        pair = (elapsed, bool(row.get("success")))
        grouped["intent"][row["intent"]].append(pair)
        grouped["route"][str(row.get("route") or "unknown")].append(pair)
        grouped["provider"][str(row.get("provider") or "none")].append(pair)
        grouped["complexity"][str(row.get("complexity") or "unknown")].append(pair)
        grouped["outcome"]["successful" if row.get("success") else "failed"].append(pair)
        for tool in row.get("tools") or ["none"]:
            grouped["tool"][tool].append(pair)

    totals = [_task_elapsed(row) for row in rows]
    first_actions = [float((row.get("metrics") or {}).get("time_to_first_action_ms"))
                     for row in rows
                     if isinstance((row.get("metrics") or {}).get("time_to_first_action_ms"),
                                   (int, float))]
    stage_names = ("route_classification_ms", "provider_ms", "tool_ms",
                   "verification_ms", "task_total_ms")
    stage_summary = {
        name: _stats([
            float(row["stage_latencies"][name])
            for row in rows
            if isinstance((row.get("stage_latencies") or {}).get(name), (int, float))
        ])
        for name in stage_names
    }
    report = {
        "schema_version": 1,
        "mode": "automated_local_http_text_diagnostic",
        "formal_field_evidence": False,
        "session_id": session,
        "quality_session_id": str(evidence_identity.get("quality_session_id") or ""),
        "release_version": RELEASE_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        **_git_state(),
        "sample_count": len(rows),
        "distinct_intents": len({row["intent"] for row in rows}),
        "distinct_routes": len({str(row.get("route") or "unknown") for row in rows}),
        "total_latency": _stats(totals),
        "first_action_latency": _stats(first_actions),
        "stage_latency": stage_summary,
        "failure_rate": round(sum(not row.get("success") for row in rows) / len(rows), 4),
        "groups": {
            dimension: [
                {
                    "name": name,
                    **_stats([elapsed for elapsed, _success in values]),
                    "failure_rate": round(
                        sum(not success for _elapsed, success in values) / len(values), 4
                    ),
                }
                for name, values in sorted(items.items())
            ]
            for dimension, items in grouped.items()
        },
        "slowest_10": sorted(rows, key=_task_elapsed, reverse=True)[:10],
        "rows": rows,
        "privacy": "no_prompts_responses_urls_accounts_paths_or_payloads",
        "honesty": "diagnostic_only_not_voice_or_windows_field_acceptance",
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--timeout", type=float, default=35.0)
    args = parser.parse_args()
    report = run(args.endpoint, args.output, max(1.0, args.timeout))
    print(json.dumps({key: report[key] for key in (
        "mode", "sample_count", "distinct_intents", "distinct_routes",
        "total_latency", "first_action_latency", "slowest_10")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
