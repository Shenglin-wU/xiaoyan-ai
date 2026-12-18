"""Privacy-safe status for the full Xiaoyan product goal.

This is the operator-facing bridge between the user's broad target and the
many lower-level reports. It does not create evidence; it only summarizes
current proof and gaps.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app import paths


REPORTS_DIR = paths.PROJECT_ROOT / "reports"

LABELS: dict[str, str] = {
    "quality_baseline": "基準量測與品質樣本",
    "realtime_voice": "即時語音、辨識與朗讀",
    "understanding_memory": "指令理解、上下文與記憶",
    "cross_app_operation": "跨軟體與本機操作",
    "visual_perception": "網站與畫面視覺理解",
    "deterministic_routes": "明確任務直通與速度",
    "long_standby_recovery": "長時間待機與故障恢復",
    "skill_marketplace": "技能教學、官網上傳與跨用戶下載",
    "formal_release_readiness": "正式上線驗收",
}

PRIORITY: tuple[str, ...] = (
    "realtime_voice",
    "quality_baseline",
    "formal_release_readiness",
    "cross_app_operation",
    "deterministic_routes",
    "visual_perception",
    "long_standby_recovery",
    "skill_marketplace",
    "understanding_memory",
)


def _read_json(path: Path) -> dict[str, Any]:
    from app.runtime.release_status import read_json_dict

    return read_json_dict(path)


def _clean_item(row: dict[str, Any]) -> dict[str, Any]:
    key = str(row.get("key") or "")
    blockers = [str(item) for item in list(row.get("blockers") or [])[:12]]
    evidence = [str(item) for item in list(row.get("evidence") or [])[:12]]
    return {
        "key": key,
        "label": LABELS.get(key, key),
        "passed": row.get("passed") is True,
        "validation": str(row.get("validation") or ""),
        "blockers": blockers,
        "evidence": evidence,
    }


def _priority_key(item: dict[str, Any]) -> tuple[int, str]:
    key = item.get("key") or ""
    try:
        idx = PRIORITY.index(key)
    except ValueError:
        idx = len(PRIORITY)
    return idx, key


def _next_actions(report: dict[str, Any], failed: list[dict[str, Any]]) -> list[str]:
    actions: list[str] = []
    blockers = {f"{item['key']}:{b}" for item in failed for b in item.get("blockers", [])}
    if any("physical_mic" in b or "voice" in b or "tts" in b for b in blockers):
        actions.append("用桌面對話球的實體麥克風收集語音辨識與開始朗讀樣本。")
    if any(item["key"] == "quality_baseline" for item in failed):
        actions.append("收集真實產品任務延遲樣本，補齊 P50/P95 與失敗率。")
    if any(item["key"] == "formal_release_readiness" for item in failed):
        actions.append("依照實機驗收入口補 Windows 10/11、中文帳號、更新、解除安裝等證據。")
    if any(item["key"] == "cross_app_operation" for item in failed):
        actions.append("用真實桌面球測試資料夾、檔案、LINE、瀏覽器工具操作。")
    if any(item["key"] == "skill_marketplace" for item in failed):
        actions.append("重新跑技能市集 live smoke，確認上傳、列表、下載 zip、安裝都通過。")
    for action in report.get("next_actions") or []:
        text = str(action).strip()
        if text and text not in actions and not _looks_mojibake(text):
            actions.append(text)
        if len(actions) >= 10:
            break
    return actions[:10]


def _looks_mojibake(text: str) -> bool:
    # Keep generated user-facing text clean even if older report labels were
    # produced before encoding cleanup.
    if "\ufffd" in text:
        return True
    return text.count("?") >= 3 and text.count("?") / max(1, len(text)) > 0.08


def summary(*, reports_dir: Path | None = None) -> dict[str, Any]:
    root = reports_dir or REPORTS_DIR
    report = _read_json(root / "goal-acceptance-matrix.json")
    raw_items = report.get("items") if isinstance(report.get("items"), list) else []
    items = [_clean_item(row) for row in raw_items if isinstance(row, dict) and row.get("key")]
    passed = [item for item in items if item["passed"]]
    failed = sorted([item for item in items if not item["passed"]], key=_priority_key)
    return {
        "schema_version": 1,
        "target": "basic_usable_taiwan_jarvis_path",
        "all_passed": bool(report.get("all_passed")) if report else False,
        "passed_count": int(report.get("passed_count") or len(passed)),
        "total_count": int(report.get("total_count") or len(items)),
        "completion_ratio": report.get("completion_ratio"),
        "items": sorted(items, key=_priority_key),
        "failed_items": failed,
        "next_focus": failed[0] if failed else None,
        "next_actions": _next_actions(report, failed),
        "report_present": bool(report),
        "privacy": "goal_keys_status_counts_evidence_paths_and_reason_codes_only_no_user_content",
    }
