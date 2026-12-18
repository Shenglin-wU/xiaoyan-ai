"""Offline route/graph acceptance evidence for the canonical task architecture.

This runner does not touch the user's computer.  It proves routing ownership and
graph semantics; real Windows actions remain a separate field-test requirement.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import RELEASE_VERSION  # noqa: E402
from app.agent import route_ownership, task_complexity, task_graph  # noqa: E402
from app.runtime import quality_session  # noqa: E402


_MOJIBAKE_MARKERS = ("\ufffd", "Ã", "Â", "銝", "雿", "撟")


def _git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
            encoding="utf-8", errors="strict",
        ).strip().lower()
    except (OSError, subprocess.SubprocessError):
        return ""


def _assert_text_integrity(value) -> None:
    if isinstance(value, str):
        if any(marker in value for marker in _MOJIBAKE_MARKERS):
            raise ValueError("task_complexity_report_contains_mojibake")
    elif isinstance(value, dict):
        for key, item in value.items():
            _assert_text_integrity(key)
            _assert_text_integrity(item)
    elif isinstance(value, list):
        for item in value:
            _assert_text_integrity(item)


def write_verified_json(output: Path, report: dict) -> dict:
    """Write strict UTF-8 JSON, then prove stdlib json.load can read it."""
    output.parent.mkdir(parents=True, exist_ok=True)
    _assert_text_integrity(report)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        errors="strict",
        newline="\n",
    )
    with output.open("r", encoding="utf-8", errors="strict", newline="") as handle:
        loaded = json.load(handle)
    _assert_text_integrity(loaded)
    if loaded != report:
        raise ValueError("task_complexity_report_roundtrip_mismatch")
    return loaded


SIMPLE_CASES = [
    ("S01", "早安", "L0_conversational"),
    ("S02", "你好", "L0_conversational"),
    ("S03", "哈囉", "L0_conversational"),
    ("S04", "你有聽到我說話嗎", "L0_conversational"),
    ("S05", "你在嗎", "L0_conversational"),
    ("S06", "停止", "L1_deterministic_single_action"),
    ("S07", "取消", "L1_deterministic_single_action"),
    ("S08", "等一下", "L1_deterministic_single_action"),
    ("S09", "現在幾點", "L1_deterministic_single_action"),
    ("S10", "今天幾號", "L1_deterministic_single_action"),
    ("S11", "今天星期幾", "L1_deterministic_single_action"),
    ("S12", "楊梅天氣如何", "L1_deterministic_single_action"),
    ("S13", "台北今天會下雨嗎", "L1_deterministic_single_action"),
    ("S14", "新竹現在氣溫", "L1_deterministic_single_action"),
    ("S15", "幫我截圖", "L1_deterministic_single_action"),
    ("S16", "擷取畫面", "L1_deterministic_single_action"),
    ("S17", "小言目前版本", "L1_deterministic_single_action"),
    ("S18", "檢查更新", "L1_deterministic_single_action"),
    ("S19", "更新小言", "L1_deterministic_single_action"),
    ("S20", "幫我找電腦裡的成交報表", "L1_deterministic_single_action"),
    ("S21", "找我電腦內姓名相似的檔案", "L1_deterministic_single_action"),
    ("S22", "搜尋本機的合約", "L1_deterministic_single_action"),
    ("S23", "找桌面的估價單", "L1_deterministic_single_action"),
    ("S24", "搜尋下載資料夾的合約", "L1_deterministic_single_action"),
    ("S25", "查找文件資料夾的報告", "L1_deterministic_single_action"),
    ("S26", "打開電腦裡的成交報表", "L1_deterministic_single_action"),
    ("S27", "開啟桌面的簡報檔案", "L1_deterministic_single_action"),
    ("S28", "打開下載資料夾", "L1_deterministic_single_action"),
    ("S29", "開啟文件資料夾", "L1_deterministic_single_action"),
    ("S30", "打開圖片資料夾", "L1_deterministic_single_action"),
    ("S31", "打開 LINE", "L1_deterministic_single_action"),
    ("S32", "開啟 Chrome", "L1_deterministic_single_action"),
    ("S33", "啟動記事本", "L1_deterministic_single_action"),
    ("S34", "打開 Excel", "L1_deterministic_single_action"),
    ("S35", "開啟 Word", "L1_deterministic_single_action"),
    ("S36", "打開 YouTube", "L1_deterministic_single_action"),
    ("S37", "打開 Gmail 網站", "L1_deterministic_single_action"),
    ("S38", "開啟 Facebook 網頁", "L1_deterministic_single_action"),
    ("S39", "打開 ChatGPT 網站", "L1_deterministic_single_action"),
    ("S40", "播放音樂", "L1_deterministic_single_action"),
    ("S41", "YouTube 播放輕音樂", "L1_deterministic_single_action"),
    ("S42", "開啟 YouTube 播放工作音樂", "L1_deterministic_single_action"),
    ("S43", "打開 LINE 軟體", "L1_deterministic_single_action"),
    ("S44", "啟動 Chrome 瀏覽器", "L1_deterministic_single_action"),
    ("S45", "打開桌面資料夾", "L1_deterministic_single_action"),
    ("S46", "開啟下載資料夾", "L1_deterministic_single_action"),
    ("S47", "幫我找本機圖片檔案", "L1_deterministic_single_action"),
    ("S48", "搜尋電腦內影片", "L1_deterministic_single_action"),
    ("S49", "查找我電腦裡的 Word 文件", "L1_deterministic_single_action"),
    ("S50", "打開本機的資料夾", "L1_deterministic_single_action"),
]


COMPLEX_CASES = [
    ("C01", "本機資料整理成 PDF", "L2_bounded_multi_step", ["read_local_data", "create_pdf"]),
    ("C02", "網路研究後建立比較表", "L3_agentic_research", ["research", "compare", "create_table"]),
    ("C03", "從圖片整理物件摘要", "L2_bounded_multi_step", ["read_image", "write_summary"]),
    ("C04", "從 Word 整理物件摘要", "L2_bounded_multi_step", ["read_document", "write_summary"]),
    ("C05", "研究房市資料並建立簡報", "L3_agentic_research", ["research", "verify_sources", "create_slides"]),
    ("C06", "撰寫草稿，預覽、確認後發布", "L4_cross_app_workflow", ["draft", "preview", "confirm", "publish", "verify"]),
    ("C07", "整理下載資料夾並產生報告", "L2_bounded_multi_step", ["inspect", "organize", "create_report"]),
    ("C08", "研究三個房產平台並比較", "L3_agentic_research", ["research", "verify_sources", "compare"]),
    ("C09", "讀取物件圖片與文件後建立 PDF", "L2_bounded_multi_step", ["read_image", "read_document", "create_pdf"]),
    ("C10", "整理物件資料後填入網站表單並等待確認", "L4_cross_app_workflow", ["prepare", "fill", "verify_preview", "confirm"]),
]


def run() -> dict:
    simple = []
    for case_id, text, expected in SIMPLE_CASES:
        started = time.perf_counter_ns()
        decision = task_complexity.classify(text)
        classifier_latency_ms = (time.perf_counter_ns() - started) / 1_000_000
        passed = decision.level.value == expected and task_complexity.is_provider_forbidden(decision)
        simple.append({
            "id": case_id, "input": text,
            "expected": expected, "actual": decision.level.value,
            "intent": decision.intent, "owner": decision.owner,
            "provider_forbidden": task_complexity.is_provider_forbidden(decision),
            "classifier_latency_ms": round(classifier_latency_ms, 4),
            "task_latency_ms": None,
            "passed": passed,
        })

    complex_rows = []
    for case_id, text, expected, actions in COMPLEX_CASES:
        started = time.perf_counter_ns()
        decision = task_complexity.classify(text)
        u = {
            "goal": text,
            "requested_actions": actions,
            "success_conditions": [f"verified:{action}" for action in actions],
        }
        graph = task_graph.build(case_id.lower(), text, decision.level.value, u)
        schema_ok = all(
            key in graph for key in (
                "task_id", "goal", "subtasks", "dependencies", "current_step",
                "completed_steps", "artifacts", "verification", "failure_reason",
            )
        ) and all(step.get("success_condition") for step in graph["subtasks"])
        graph_build_latency_ms = (time.perf_counter_ns() - started) / 1_000_000
        complex_rows.append({
            "id": case_id, "input": text,
            "expected": expected, "actual": decision.level.value,
            "owner": decision.owner, "steps": len(graph["subtasks"]),
            "tools": [], "verification": "contract_valid" if schema_ok else "invalid",
            "retries": 0,
            "classifier_and_graph_build_latency_ms": round(graph_build_latency_ms, 4),
            "task_latency_ms": None,
            "final_result": "offline_graph_pass" if schema_ok and decision.level.value == expected else "failed",
            "passed": schema_ok and decision.level.value == expected,
            "field_test_required": True,
        })

    identity = quality_session.event_identity(create=False)
    classifier_slowest = sorted(
        simple,
        key=lambda row: row["classifier_latency_ms"],
        reverse=True,
    )[:10]
    return {
        "metadata": {
            "release_version": RELEASE_VERSION,
            "git_commit": _git_commit(),
            "quality_session_id": str(identity.get("quality_session_id") or ""),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "evidence_type": "offline_route_and_graph_contract",
            "task_latency_measured": False,
        },
        "route_ownership_matrix": [
            {"intent": intent, "complexity": level, "owner": owner}
            for intent, level, owner in route_ownership.ROUTE_OWNERSHIP_MATRIX
        ],
        "simple": simple,
        "complex": complex_rows,
        "summary": {
            "simple_passed": sum(row["passed"] for row in simple),
            "simple_total": len(simple),
            "simple_success_rate": round(sum(row["passed"] for row in simple) / len(simple), 4),
            "complex_offline_passed": sum(row["passed"] for row in complex_rows),
            "complex_total": len(complex_rows),
            "complex_field_test_completed": 0,
        },
        "slowest_classifier_10": classifier_slowest,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    report = run()
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        output = Path(args.output)
        write_verified_json(output, report)
    print(rendered)
    return 0 if report["summary"]["simple_success_rate"] >= 0.98 else 1


if __name__ == "__main__":
    raise SystemExit(main())
