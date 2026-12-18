"""Build the product-goal acceptance matrix for the 90-point target.

This is evidence tracking, not marketing. Each row maps a user-facing goal to
the strongest currently available proof and keeps contract-only checks separate
from real field evidence.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.runtime import marketplace_evidence  # noqa: E402


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _exists(root: Path, rel: str) -> bool:
    return (root / rel).is_file()


def _evidence(root: Path, *paths: str) -> list[str]:
    return [path for path in paths if _exists(root, path)]


def _item(
    key: str,
    label: str,
    *,
    passed: bool,
    validation: str,
    evidence: list[str] | None = None,
    blockers: list[str] | None = None,
    next_actions: list[str] | None = None,
    privacy: str = "summary_only_no_messages_audio_urls_accounts_paths",
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "passed": bool(passed),
        "validation": validation,
        "evidence": evidence or [],
        "blockers": blockers or [],
        "next_actions": next_actions or [],
        "privacy": privacy,
    }


def _dedupe_actions(actions: list[str], *, limit: int) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for action in actions:
        text = str(action).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        unique.append(text)
        if len(unique) >= limit:
            break
    return unique


def _quality_item(root: Path) -> dict[str, Any]:
    quality = _read(root / "reports" / "field-quality-readiness.json")
    operation = _read(root / "reports" / "operation-speed-report.json")
    missing = [
        str(row.get("name"))
        for row in quality.get("missing_samples") or []
        if isinstance(row, dict) and row.get("name")
    ]
    blockers: list[str] = []
    if quality.get("evidence_ready") is not True:
        blockers.extend(f"missing_quality_sample:{name}" for name in missing)
    if int(operation.get("task_samples") or 0) <= 0:
        blockers.append("operation_speed_samples_missing")
    return _item(
        "quality_baseline",
        "基準量測與品質樣本",
        passed=not blockers,
        validation="verified_live" if not blockers else "missing_live_quality_evidence",
        evidence=_evidence(
            root,
            "reports/field-quality-readiness.json",
            "reports/quality_baseline.json",
            "reports/operation-speed-report.json",
            "reports/quality-evidence-audit.json",
        ),
        blockers=blockers,
        next_actions=["透過桌面對話球收集缺少的產品任務與語音延遲樣本。"] if blockers else [],
    )


def _voice_item(root: Path) -> dict[str, Any]:
    voice = _read(root / "reports" / "voice-evidence-preflight.json")
    stt = _read(root / "reports" / "stt-accuracy-baseline.json")
    blockers = list(voice.get("blockers") or [])
    warnings = list(voice.get("warnings") or [])
    synthetic_ok = bool(stt.get("ok") is True)
    if not synthetic_ok:
        blockers.append("synthetic_stt_baseline_not_ready")
    passed = bool(voice.get("passed") is True and synthetic_ok)
    validation = "verified_physical_mic" if passed else (
        "synthetic_and_contract_only" if synthetic_ok and blockers else "missing_voice_evidence"
    )
    return _item(
        "realtime_voice",
        "即時語音辨識與回覆",
        passed=passed,
        validation=validation,
        evidence=_evidence(
            root,
            "reports/voice-evidence-preflight.json",
            "reports/stt-accuracy-baseline.json",
            "reports/voice-tts-self-test.json",
        ),
        blockers=blockers + [f"warning:{w}" for w in warnings[:3]],
        next_actions=(voice.get("next_actions") or [])[:3] if not passed else [],
    )


def _understanding_item(root: Path) -> dict[str, Any]:
    report = _read(root / "reports" / "understanding-baseline.json")
    ok = bool(report.get("target_met") is True)
    accuracy = report.get("case_accuracy")
    return _item(
        "understanding_memory",
        "理解、記憶與個人化",
        passed=ok,
        validation="verified_baseline" if ok else "baseline_missing_or_below_target",
        evidence=_evidence(root, "reports/understanding-baseline.json"),
        blockers=[] if ok else ["understanding_baseline_target_not_met"],
        next_actions=[] if ok else ["執行：python scripts/understanding_baseline.py"],
        privacy=f"aggregate_accuracy_only case_accuracy={accuracy}",
    )


def _local_operation_item(root: Path) -> dict[str, Any]:
    contract = _read(root / "reports" / "local-operation-preflight.json")
    field = _read(root / "reports" / "local-operation-field-readiness.json")
    blockers = list(field.get("blockers") or [])
    if contract.get("passed") is not True:
        blockers.append("local_operation_contract_preflight_failed")
    passed = bool(contract.get("passed") is True and field.get("passed") is True)
    return _item(
        "cross_app_operation",
        "跨軟體操作與 LINE 任務",
        passed=passed,
        validation="verified_product_field" if passed else (
            "contract_passed_field_missing" if contract.get("passed") is True else "contract_failed"
        ),
        evidence=_evidence(
            root,
            "reports/local-operation-preflight.json",
            "reports/local-operation-field-readiness.json",
            "reports/local-operation-field-session-run.json",
            "reports/line-visible-probe.json",
        ),
        blockers=blockers,
        next_actions=(field.get("next_actions") or [])[:3] if not passed else [],
    )


def _visual_item(root: Path) -> dict[str, Any]:
    evidence = _evidence(
        root,
        "reports/visual_perception_verification_2026-07-16.md",
        "reports/browser_full_window_verification_2026-07-16.md",
    )
    passed = len(evidence) >= 2
    return _item(
        "visual_perception",
        "視覺感知與網頁理解",
        passed=passed,
        validation="verified_report" if passed else "verification_report_missing",
        evidence=evidence,
        blockers=[] if passed else ["visual_or_full_window_report_missing"],
        next_actions=[] if passed else ["補跑視覺感知與全視窗瀏覽器驗證。"],
    )


def _deterministic_item(root: Path) -> dict[str, Any]:
    operation = _read(root / "reports" / "operation-speed-report.json")
    route_coverage = operation.get("fast_route_coverage")
    missing_groups = (
        (operation.get("critical_local_operations") or {}).get("missing_groups") or []
    )
    report_exists = _exists(root, "reports/deterministic_routes_verification_2026-07-16.md")
    coverage_ok = route_coverage is not None and float(route_coverage or 0) >= 0.80
    passed = bool(report_exists and coverage_ok and not missing_groups)
    blockers: list[str] = []
    if not report_exists:
        blockers.append("deterministic_routes_report_missing")
    if not coverage_ok:
        blockers.append("fast_route_coverage_below_80_percent")
    blockers.extend(f"missing_critical_operation:{name}" for name in missing_groups[:5])
    return _item(
        "deterministic_routes",
        "明確任務直通與速度",
        passed=passed,
        validation="verified_fast_route" if passed else "partial_fast_route",
        evidence=_evidence(
            root,
            "reports/deterministic_routes_verification_2026-07-16.md",
            "reports/operation-speed-report.json",
        ),
        blockers=blockers,
        next_actions=(operation.get("next_actions") or [])[:3] if blockers else [],
    )


def _soak_item(root: Path) -> dict[str, Any]:
    soak = _read(root / "reports" / "standby-soak-8h.json")
    auto = _read(root / "reports" / "standby-soak-auto-promote.json")
    passed = bool(
        soak.get("running") is False
        and soak.get("ok") is True
        and float(soak.get("duration_s") or 0) >= 8 * 3600
        and int(soak.get("failure_count") or 0) == 0
    )
    running = bool(
        soak.get("running") is True
        or (auto.get("live_status") or {}).get("running") is True
    )
    return _item(
        "long_standby_recovery",
        "長時間待機與故障恢復",
        passed=passed,
        validation="verified_8h_soak" if passed else (
            "soak_running" if running else "soak_missing_or_failed"
        ),
        evidence=_evidence(
            root,
            "reports/standby-soak-8h.json",
            "reports/standby-soak-auto-promote.json",
        ),
        blockers=[] if passed else ["eight_hour_soak_not_complete"],
        next_actions=[
            "讓目前 8 小時待機測試跑完；auto-promote watcher 會刷新正式 gate。"
        ] if running else ["重新啟動 8 小時待機測試。"],
    )


def _skill_item(root: Path) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    try:
        paths = sorted((root / "reports").glob("skill-marketplace-live-smoke*.json"))
    except OSError:
        paths = []
    if not paths:
        paths = [root / "reports" / "skill-marketplace-live-smoke.json"]
    evidence_paths: list[str] = []
    for path in paths:
        try:
            evidence_paths.append(str(path.relative_to(root)).replace("\\", "/"))
        except ValueError:
            evidence_paths.append(str(path).replace("\\", "/"))
        row = _read(path)
        if row:
            row["_source"] = str(path)
            candidates.append(row)
    verified = [row for row in candidates if marketplace_evidence.validate(row)["passed"]]
    live = verified[0] if verified else (candidates[-1] if candidates else {})
    preflight = _read(root / "reports" / "skill-marketplace-preflight.json")
    evidence = live.get("marketplace_evidence") if isinstance(live.get("marketplace_evidence"), dict) else {}
    validation = marketplace_evidence.validate(live)
    passed = validation["passed"]
    blockers: list[str] = []
    if preflight.get("passed") is not True:
        blockers.append("skill_marketplace_preflight_failed")
    if not passed:
        blockers.append("skill_marketplace_cross_user_not_verified")
    return _item(
        "skill_marketplace",
        "跨用戶技能上傳、下載與學習",
        passed=passed,
        validation="verified_live_cross_user" if passed else validation["validation"],
        evidence=sorted(set(evidence_paths + _evidence(
            root,
            "reports/skill-marketplace-live-smoke.json",
            "reports/skill-marketplace-preflight.json",
        ))),
        blockers=blockers,
        next_actions=[] if passed else ["用測試帳號重跑技能上傳、公開列表、下載與安裝 live smoke。"],
        privacy="no_passwords_tokens_emails_or_private_skill_content",
    )


def _release_item(root: Path) -> dict[str, Any]:
    formal = _read(root / "reports" / "formal-release-gate.json")
    dashboard = _read(root / "reports" / "release-dashboard.json")
    field = _read(root / "reports" / "field-acceptance-status.json")
    passed = bool(formal.get("release_gate_passed") is True)
    blockers = list(formal.get("missing_required_gates") or [])
    return _item(
        "formal_release_readiness",
        "正式上線驗收",
        passed=passed,
        validation="formal_gate_passed" if passed else (dashboard.get("stage") or "formal_gate_not_passed"),
        evidence=_evidence(
            root,
            "reports/formal-release-gate.json",
            "reports/release-dashboard.json",
            "reports/field-acceptance-status.json",
            "reports/official-site-readiness.json",
            "reports/public-release-packet.json",
        ),
        blockers=blockers,
        next_actions=(dashboard.get("next_actions") or [])[:5] if not passed else [],
        privacy=f"field_acceptance={field.get('passed_count')}/{field.get('total_count')}",
    )


def build(root: Path = ROOT) -> dict[str, Any]:
    items = [
        _quality_item(root),
        _voice_item(root),
        _understanding_item(root),
        _local_operation_item(root),
        _visual_item(root),
        _deterministic_item(root),
        _soak_item(root),
        _skill_item(root),
        _release_item(root),
    ]
    passed_count = sum(1 for item in items if item["passed"])
    total_count = len(items)
    blockers = [
        f"{item['key']}:{blocker}"
        for item in items
        if not item["passed"]
        for blocker in item.get("blockers", [])
    ]
    return {
        "schema_version": 1,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "target": "taiwan_jarvis_90",
        "passed_count": passed_count,
        "total_count": total_count,
        "completion_ratio": round(passed_count / total_count, 4) if total_count else 0.0,
        "all_passed": passed_count == total_count,
        "items": items,
        "blockers": blockers,
        "next_actions": _dedupe_actions([
            action
            for item in items
            if not item["passed"]
            for action in item.get("next_actions", [])
        ], limit=12),
        "honesty": "contract_tests_are_not_counted_as_physical_field_evidence",
        "privacy": "summary_only_no_messages_audio_urls_accounts_paths_or_payloads",
    }


def write_markdown(report: dict[str, Any], path: Path) -> None:
    lines = [
        "# 小言 AI 90 分目標驗收矩陣",
        "",
        f"- 產生時間：{report.get('generated_at')}",
        f"- 通過項目：{report.get('passed_count')} / {report.get('total_count')}",
        f"- 完成比例：{report.get('completion_ratio')}",
        f"- 全部通過：{report.get('all_passed')}",
        "",
        "## 項目",
    ]
    for item in report.get("items") or []:
        mark = "通過" if item.get("passed") else "未通過"
        lines.extend([
            "",
            f"### {item.get('label')} [{mark}]",
            f"- key：`{item.get('key')}`",
            f"- validation：`{item.get('validation')}`",
            f"- evidence：{', '.join(item.get('evidence') or []) or '無'}",
            f"- blockers：{', '.join(item.get('blockers') or []) or '無'}",
        ])
    lines.extend(["", "## 下一步"])
    for action in report.get("next_actions") or []:
        lines.append(f"- {action}")
    lines.extend(["", f"隱私：{report.get('privacy')}"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="reports/goal-acceptance-matrix.json")
    parser.add_argument("--markdown", default="reports/goal-acceptance-matrix.md")
    parser.add_argument("--enforce", action="store_true")
    args = parser.parse_args()
    report = build(ROOT)
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    markdown = Path(args.markdown)
    if not markdown.is_absolute():
        markdown = ROOT / markdown
    write_markdown(report, markdown)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if args.enforce and report.get("all_passed") is not True else 0


if __name__ == "__main__":
    raise SystemExit(main())
