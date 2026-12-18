"""Summarize Xiaoyan computer-operation speed from privacy-safe telemetry.

This report answers a practical release question: did common computer actions
move from slow tool-loop handling into faster deterministic/direct routes?

Input rows come from ``app.runtime.quality_metrics`` only. They already exclude
messages, URLs, accounts, file paths, and tool payloads; this script keeps that
boundary and reports labels, counts, and timings only.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.runtime import quality_metrics, quality_session  # noqa: E402


LOCAL_OPERATION_SESSION = ROOT / "reports" / "local-operation-field-session-run.json"
FAST_ROUTES = {"direct", "direct_local", "deterministic_tool"}
SLOW_ROUTES = {"tool_loop"}
TARGET_FAST_COVERAGE = 0.70
TARGET_FAST_P95_MS = 3000
TARGET_TOOL_LOOP_P95_MS = 10000
CRITICAL_LOCAL_INTENTS = {
    "direct_open_app": ("open_app", "open app", "打開軟體"),
    "direct_open_file_manager": ("file_manager", "open file manager", "打開檔案總管/資料夾"),
    "direct_open_path": ("open_path", "open explicit path", "打開指定檔案或路徑"),
    "direct_open_common_folder": ("open_folder", "open common folder", "打開桌面/下載/文件等資料夾"),
    "direct_open_any_local_item": ("open_local_item", "open local file", "搜尋並打開本機檔案"),
    "direct_open_named_local_item": ("open_local_item", "open local file", "打開指定資料夾內檔案"),
    "direct_line_read": ("line_read", "read visible LINE", "讀取目前可見 LINE 訊息"),
    "direct_line_reply_drafted": ("line_reply", "draft LINE reply", "輸入 LINE 回覆草稿"),
    "direct_line_reply_sent": ("line_reply_send", "send confirmed LINE reply", "確認後送出 LINE 回覆"),
}
CRITICAL_LOCAL_GROUPS = {
    "open_app",
    "file_manager",
    "open_path",
    "open_folder",
    "open_local_item",
    "line_read",
    "line_reply",
}
OPTIONAL_HIGH_RISK_LOCAL_GROUPS = {
    "line_reply_send",
}
CRITICAL_LOCAL_PREFIXES = (
    ("direct_open_app", "open_app", "打開軟體"),
    ("direct_open_file_manager", "file_manager", "打開檔案總管/資料夾"),
    ("direct_open_path", "open_path", "打開指定檔案或路徑"),
    ("direct_open_common_folder", "open_folder", "打開桌面/下載/文件等資料夾"),
    ("direct_open_any_local_item", "open_local_item", "搜尋並打開本機檔案"),
    ("direct_open_named_local_item", "open_local_item", "打開指定資料夾內檔案"),
    ("direct_line_read", "line_read", "讀取目前可見 LINE 訊息"),
    ("direct_line_reply_drafted", "line_reply", "輸入 LINE 回覆草稿"),
    ("direct_line_reply_sent", "line_reply_send", "確認後送出 LINE 回覆"),
)
LOCAL_OPERATION_INTENT_MAP = {
    "task-31": "direct_open_app",
    "task-32": "direct_open_common_folder",
    "task-33": "direct_open_named_local_item",
    "task-34": "direct_line_read",
    "task-35": "direct_line_reply_drafted",
    "task-36": "direct_line_reply_sent",
    "task-37": "direct_open_file_manager",
    "task-38": "direct_open_path",
}


def _release_version() -> str:
    return str(quality_metrics.RELEASE_VERSION or "dev").strip() or "dev"


def _is_current_field_row(row: dict[str, Any], current_version: str) -> bool:
    del current_version
    return row.get("field_evidence") is True and quality_session.matches(row)


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * fraction) - 1))
    return round(ordered[index], 1)


def _timing(values: list[float]) -> dict[str, Any]:
    return {
        "samples": len(values),
        "p50_ms": _percentile(values, 0.50),
        "p95_ms": _percentile(values, 0.95),
        "max_ms": round(max(values), 1) if values else None,
    }


def _row_elapsed(row: dict[str, Any]) -> float | None:
    metrics = row.get("metrics") or {}
    return _number(metrics.get("total_elapsed_ms"))


def _is_completed_local_status(status: Any) -> bool:
    return str(status or "").strip().lower() in {"done", "completed", "已完成"}


def _is_expected_local_session_completion(task_id: str, row: dict[str, Any]) -> bool:
    """Focused local-operation session semantics.

    A LINE reply draft is intentionally safe: it stops after placing text in the
    input box and waits for a separate send confirmation. That is success for
    task-35, not a failed operation.
    """
    status = str(row.get("status") or "").strip().lower()
    reason = str(row.get("reason") or "")
    if _is_completed_local_status(status):
        return True
    return task_id == "task-35" and reason == "direct_line_reply_drafted"


def _local_operation_session_rows(path: Path = LOCAL_OPERATION_SESSION) -> list[dict[str, Any]]:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return []
    if not isinstance(report, dict) or report.get("mode") != "product_http":
        return []
    rows = report.get("results")
    if not isinstance(rows, list):
        return []
    converted: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict) or row.get("sent") is not True:
            continue
        task_id = str(row.get("id") or "")
        intent = LOCAL_OPERATION_INTENT_MAP.get(task_id)
        if not intent:
            continue
        elapsed = _number(row.get("elapsed_ms"))
        verified_steps = int(row.get("verified_steps") or 0)
        success = (
            row.get("ok") is True
            and _is_expected_local_session_completion(task_id, row)
            and verified_steps > 0
        )
        converted.append({
            "source": "local_operation_field_session",
            "field_evidence": True,
            "release_version": _release_version(),
            "success": success,
            "route": "direct_local",
            "intent": intent,
            "metrics": {"total_elapsed_ms": elapsed},
            "task_id": task_id,
            "verified_steps": verified_steps,
        })
    return converted


def _group_timing(rows: list[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    grouped: dict[str, list[float]] = defaultdict(list)
    counts: dict[str, int] = defaultdict(int)
    successes: dict[str, int] = defaultdict(int)
    for row in rows:
        label = str(row.get(field) or "unknown")
        counts[label] += 1
        if row.get("success"):
            successes[label] += 1
        elapsed = _row_elapsed(row)
        if elapsed is not None:
            grouped[label].append(elapsed)
    result = []
    for label, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        timing = _timing(grouped.get(label, []))
        result.append({
            field: label,
            "count": count,
            "success_rate": round(successes[label] / count, 4) if count else None,
            **timing,
        })
    return result


def _route_intent_timing(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[float]] = defaultdict(list)
    counts: dict[tuple[str, str], int] = defaultdict(int)
    successes: dict[tuple[str, str], int] = defaultdict(int)
    for row in rows:
        route = str(row.get("route") or "unknown")
        intent = str(row.get("intent") or "unknown")
        key = (route, intent)
        counts[key] += 1
        if row.get("success"):
            successes[key] += 1
        elapsed = _row_elapsed(row)
        if elapsed is not None:
            grouped[key].append(elapsed)
    result = []
    for (route, intent), count in sorted(
        counts.items(),
        key=lambda item: (
            -(_timing(grouped.get(item[0], []))["p95_ms"] or 0),
            -item[1],
            item[0][0],
            item[0][1],
        ),
    ):
        timing = _timing(grouped.get((route, intent), []))
        result.append({
            "route": route,
            "intent": intent,
            "count": count,
            "success_rate": round(successes[(route, intent)] / count, 4) if count else None,
            **timing,
        })
    return result


def _critical_mapping(intent: str) -> tuple[str, str] | None:
    exact = CRITICAL_LOCAL_INTENTS.get(intent)
    if exact:
        return exact[0], exact[2]
    for prefix, group, label in CRITICAL_LOCAL_PREFIXES:
        if intent.startswith(prefix):
            return group, label
    return None


def _critical_local_coverage(rows: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    group_labels: dict[str, str] = {}
    local_session_override_groups: list[str] = []
    for row in rows:
        intent = str(row.get("intent") or "unknown")
        route = str(row.get("route") or "unknown")
        mapping = _critical_mapping(intent)
        if not mapping:
            continue
        group, label = mapping
        group_labels.setdefault(group, label)
        grouped[group].append(row)

    # The focused local-operation session is the freshest product HTTP evidence
    # for these groups. When it exists, prefer it over older field telemetry so
    # stale pre-fix samples do not keep reporting a fixed operation as slow.
    for group, group_rows in list(grouped.items()):
        local_rows = [
            row for row in group_rows
            if row.get("source") == "local_operation_field_session"
        ]
        if local_rows:
            grouped[group] = local_rows
            local_session_override_groups.append(group)

    items = []
    missing_groups = []
    slow_groups = []
    all_groups = sorted(CRITICAL_LOCAL_GROUPS | OPTIONAL_HIGH_RISK_LOCAL_GROUPS)
    optional_missing_groups = []
    for group in all_groups:
        group_rows = grouped.get(group, [])
        timings = [_row_elapsed(row) for row in group_rows]
        timings = [value for value in timings if value is not None]
        fast_count = sum(1 for row in group_rows if str(row.get("route") or "") in FAST_ROUTES)
        success_count = sum(1 for row in group_rows if row.get("success"))
        timing = _timing(timings)
        present = len(group_rows) > 0
        fast_ready = present and fast_count == len(group_rows)
        p95 = timing.get("p95_ms")
        latency_ready = p95 is not None and p95 <= TARGET_FAST_P95_MS
        optional_high_risk = group in OPTIONAL_HIGH_RISK_LOCAL_GROUPS
        if not present and optional_high_risk:
            optional_missing_groups.append(group)
        elif not present:
            missing_groups.append(group)
        elif not optional_high_risk and not latency_ready:
            slow_groups.append(group)
        items.append({
            "group": group,
            "label": group_labels.get(group) or next(
                (data[2] for data in CRITICAL_LOCAL_INTENTS.values() if data[0] == group),
                group,
            ),
            "sample_count": len(group_rows),
            "fast_route_count": fast_count,
            "fast_route_only": fast_ready,
            "success_rate": round(success_count / len(group_rows), 4) if group_rows else None,
            **timing,
            "covered": present,
            "latency_ready": latency_ready,
            "optional_high_risk": optional_high_risk,
        })
    return {
        "required_groups": sorted(CRITICAL_LOCAL_GROUPS),
        "optional_high_risk_groups": sorted(OPTIONAL_HIGH_RISK_LOCAL_GROUPS),
        "covered_groups": sorted(grouped.keys()),
        "missing_groups": missing_groups,
        "optional_high_risk_missing_groups": optional_missing_groups,
        "slow_groups": slow_groups,
        "local_session_override_groups": sorted(local_session_override_groups),
        "items": items,
        "privacy": "labels_counts_and_timings_only_no_message_content_no_paths_no_accounts",
    }


def _slow_item_is_overridden(item: dict[str, Any], critical_local: dict[str, Any]) -> bool:
    intent = str(item.get("intent") or "")
    mapping = _critical_mapping(intent)
    if not mapping:
        return False
    group = mapping[0]
    if group not in set(critical_local.get("local_session_override_groups") or []):
        return False
    for row in critical_local.get("items") or []:
        if row.get("group") == group:
            return row.get("latency_ready") is True and row.get("fast_route_only") is True
    return False


def build_report(limit: int = 1000) -> dict[str, Any]:
    current_version = _release_version()
    all_rows = quality_metrics.events(limit)
    field_rows = [row for row in all_rows if row.get("field_evidence") is True]
    rows = [row for row in field_rows if _is_current_field_row(row, current_version)]
    using_legacy_fallback = False
    legacy_unversioned_excluded = sum(
        1 for row in field_rows
        if str(row.get("release_version") or "").strip().lower() in {"", "null", "none", "unknown"}
        and row not in rows
    )
    fast_rows = [row for row in rows if str(row.get("route") or "") in FAST_ROUTES]
    slow_rows = [row for row in rows if str(row.get("route") or "") in SLOW_ROUTES]
    fast_total = len(fast_rows)
    slow_total = len(slow_rows)
    total = len(rows)
    fast_coverage = round(fast_total / total, 4) if total else None
    fast_timings = [_row_elapsed(row) for row in fast_rows]
    slow_timings = [_row_elapsed(row) for row in slow_rows]
    fast_timings = [value for value in fast_timings if value is not None]
    slow_timings = [value for value in slow_timings if value is not None]
    route_breakdown = _group_timing(rows, "route")
    intent_breakdown = _group_timing(rows, "intent")
    route_intent_breakdown = _route_intent_timing(rows)
    local_session_rows = _local_operation_session_rows()
    critical_local = _critical_local_coverage([*rows, *local_session_rows])
    slow_route_intents = [
        item for item in route_intent_breakdown
        if item.get("p95_ms") is not None
        and item.get("count", 0) >= 2
        and item.get("p95_ms", 0) > TARGET_FAST_P95_MS
        and not _slow_item_is_overridden(item, critical_local)
    ][:10]
    slow_intents = [
        item for item in intent_breakdown
        if item.get("p95_ms") is not None
        and item.get("count", 0) >= 2
        and item.get("p95_ms", 0) > TARGET_FAST_P95_MS
        and not _slow_item_is_overridden(item, critical_local)
    ][:8]
    next_actions: list[str] = []
    if total == 0:
        next_actions.append("請從 web、fast、voice_direct 或 remote_relay 收集產品任務樣本。")
    if fast_coverage is None or fast_coverage < TARGET_FAST_COVERAGE:
        next_actions.append(
            f"請把常用任務的 deterministic/direct 覆蓋率提高到至少 {int(TARGET_FAST_COVERAGE * 100)}%。"
        )
    fast_p95 = _timing(fast_timings)["p95_ms"]
    slow_p95 = _timing(slow_timings)["p95_ms"]
    if fast_p95 is not None and fast_p95 > TARGET_FAST_P95_MS:
        next_actions.append("請分析 P95 延遲偏高的 deterministic/direct handler。")
    if slow_p95 is not None and slow_p95 > TARGET_TOOL_LOOP_P95_MS:
        next_actions.append("請把反覆出現的慢速 tool_loop 意圖改成 deterministic route。")
    if slow_intents:
        names = ", ".join(str(item["intent"]) for item in slow_intents[:5])
        next_actions.append(f"請優先加速這些慢速意圖：{names}。")
    if slow_route_intents:
        names = ", ".join(
            f"{item['route']}:{item['intent']}" for item in slow_route_intents[:5]
        )
        next_actions.append(f"請檢查這些慢速 route-intent 組合：{names}。")
    if critical_local["missing_groups"]:
        next_actions.append(
            "請收集關鍵本機操作實機樣本："
            + ", ".join(critical_local["missing_groups"])
            + "。"
        )
    if critical_local["slow_groups"]:
        next_actions.append(
            "請優化關鍵本機操作延遲："
            + ", ".join(critical_local["slow_groups"])
            + "。"
        )
    return {
        "schema_version": 1,
        "release_version": current_version,
        "using_legacy_unversioned_fallback": using_legacy_fallback,
        "legacy_unversioned_excluded": legacy_unversioned_excluded,
        "task_samples": total,
        "fast_routes": sorted(FAST_ROUTES),
        "slow_routes": sorted(SLOW_ROUTES),
        "fast_route_count": fast_total,
        "tool_loop_count": slow_total,
        "fast_route_coverage": fast_coverage,
        "fast_route_latency": _timing(fast_timings),
        "tool_loop_latency": _timing(slow_timings),
        "route_breakdown": route_breakdown,
        "intent_breakdown": intent_breakdown[:12],
        "route_intent_breakdown": route_intent_breakdown[:20],
        "slow_route_intents": slow_route_intents,
        "slow_intents": slow_intents,
        "critical_local_operations": critical_local,
        "local_operation_session_samples": {
            "present": bool(local_session_rows),
            "count": len(local_session_rows),
            "passed_count": sum(1 for row in local_session_rows if row.get("success")),
            "used_for_critical_local_coverage_only": True,
            "privacy": "task_ids_intents_routes_statuses_timings_only_no_prompts_no_line_content_no_paths_no_accounts",
        },
        "targets": {
            "fast_route_coverage": TARGET_FAST_COVERAGE,
            "fast_route_p95_ms": TARGET_FAST_P95_MS,
            "tool_loop_p95_ms": TARGET_TOOL_LOOP_P95_MS,
        },
        "next_actions": next_actions,
        "privacy": "counts_and_timings_only_no_messages_urls_accounts_paths_or_payloads",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="reports/operation-speed-report.json")
    parser.add_argument("--limit", type=int, default=1000)
    args = parser.parse_args(argv)
    report = build_report(args.limit)
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
