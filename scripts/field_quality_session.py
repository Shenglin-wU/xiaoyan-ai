"""Generate the next live field-quality collection session.

This is an operator guide, not telemetry. It converts privacy-safe quality
scorecard gaps into concrete product tasks and physical voice utterances that a
tester can run in the real Xiaoyan UI. It stores no conversation content,
account data, URLs with parameters, audio, or local paths.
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

from app.runtime import quality_metrics  # noqa: E402
from app.voice import latency_metrics  # noqa: E402


MOJIBAKE_MARKERS = (
    "\ufffd",
    "嚙",
    "銝",
    "蝣",
    "摰",
    "閬",
    "霈",
    "隤",
    "",
    "",
    "",
    "",
    "",
)


TASK_PROMPTS: list[dict[str, str]] = [
    {"id": "task-01", "intent": "greeting", "route": "direct_local", "prompt": "早安"},
    {"id": "task-02", "intent": "wake_greeting", "route": "direct_local", "prompt": "小言，早安"},
    {"id": "task-03", "intent": "time", "route": "deterministic_tool", "prompt": "現在幾點？"},
    {"id": "task-04", "intent": "date", "route": "deterministic_tool", "prompt": "今天是幾月幾號？"},
    {"id": "task-05", "intent": "weather", "route": "deterministic_tool", "prompt": "今天台北天氣如何？"},
    {"id": "task-06", "intent": "weather", "route": "deterministic_tool", "prompt": "桃園楊梅今天會下雨嗎？"},
    {"id": "task-07", "intent": "weather", "route": "deterministic_tool", "prompt": "幫我查明天高雄天氣"},
    {"id": "task-08", "intent": "environment", "route": "deterministic_tool", "prompt": "幫我看這台電腦有哪些軟體可以用"},
    {"id": "task-09", "intent": "environment", "route": "deterministic_tool", "prompt": "現在瀏覽器開了哪些分頁？"},
    {"id": "task-10", "intent": "environment", "route": "deterministic_tool", "prompt": "幫我整理目前電腦狀態"},
    {"id": "task-31", "intent": "open_app", "route": "desktop", "prompt": "打開 LINE 軟體"},
    {"id": "task-32", "intent": "open_folder", "route": "desktop", "prompt": "打開下載資料夾"},
    {"id": "task-33", "intent": "open_folder_item", "route": "desktop", "prompt": "打開下載資料夾裡最新的檔案"},
    {"id": "task-34", "intent": "line_read", "route": "desktop", "prompt": "幫我讀取目前可見的 LINE 訊息"},
    {"id": "task-35", "intent": "line_reply_draft", "route": "desktop", "prompt": "幫我在目前 LINE 聊天室回覆：我晚點回你"},
    {"id": "task-36", "intent": "line_reply_send", "route": "desktop", "prompt": "確認我要送出剛剛那則 LINE 回覆，但送出前請再次跟我確認"},
    {"id": "task-11", "intent": "browser_tabs", "route": "browser", "prompt": "Chrome 現在開了哪些分頁？"},
    {"id": "task-12", "intent": "open_site", "route": "browser", "prompt": "幫我打開 YouTube"},
    {"id": "task-13", "intent": "media", "route": "browser", "prompt": "在 YouTube 播放熱血音樂"},
    {"id": "task-14", "intent": "web_search", "route": "browser", "prompt": "幫我搜尋今天房地產新聞"},
    {"id": "task-15", "intent": "web_search", "route": "browser", "prompt": "查詢桃園楊梅實價登錄資料"},
    {"id": "task-16", "intent": "document_output", "route": "deterministic_tool", "prompt": "幫我整理成 PDF"},
    {"id": "task-17", "intent": "document_output", "route": "deterministic_tool", "prompt": "幫我匯出一份重點摘要 PDF"},
    {"id": "task-18", "intent": "screenshot", "route": "desktop", "prompt": "幫我截圖"},
    {"id": "task-19", "intent": "desktop_focus", "route": "desktop", "prompt": "幫我把 Chrome 移到前景"},
    {"id": "task-20", "intent": "memory_write", "route": "direct_local", "prompt": "記住我平常使用繁體中文"},
    {"id": "task-21", "intent": "memory_read", "route": "direct_local", "prompt": "你記得我的偏好嗎？"},
    {"id": "task-22", "intent": "personalization", "route": "direct_local", "prompt": "請你叫我老闆"},
    {"id": "task-23", "intent": "personalization", "route": "direct_local", "prompt": "你的名字改成 Friday"},
    {"id": "task-24", "intent": "file_summary", "route": "deterministic_tool", "prompt": "幫我整理下載資料夾"},
    {"id": "task-25", "intent": "open_site", "route": "browser", "prompt": "打開 Google Docs"},
    {"id": "task-26", "intent": "page_inspect", "route": "browser", "prompt": "幫我看這個網頁主要內容是什麼"},
    {"id": "task-27", "intent": "cancel", "route": "interrupt", "prompt": "停止，不要繼續做"},
    {"id": "task-28", "intent": "correction", "route": "interrupt", "prompt": "不是台北，是桃園"},
    {"id": "task-29", "intent": "resume", "route": "direct_local", "prompt": "繼續"},
    {"id": "task-30", "intent": "diagnostics", "route": "deterministic_tool", "prompt": "幫我匯出小言診斷包"},
    {"id": "task-37", "intent": "file_manager", "route": "desktop", "prompt": "打開檔案總管"},
    {"id": "task-38", "intent": "open_path", "route": "desktop", "prompt": "打開桌面資料夾"},
]


VOICE_PROMPTS: list[dict[str, str]] = [
    {"id": "voice-01", "prompt": "小言，早安"},
    {"id": "voice-02", "prompt": "小言，回我話，今天有什麼事需要我幫忙？"},
    {"id": "voice-03", "prompt": "現在幾點？"},
    {"id": "voice-04", "prompt": "今天台北天氣如何？"},
    {"id": "voice-05", "prompt": "桃園楊梅今天會下雨嗎？"},
    {"id": "voice-06", "prompt": "幫我查明天高雄天氣"},
    {"id": "voice-21", "prompt": "打開 LINE 軟體"},
    {"id": "voice-22", "prompt": "打開下載資料夾"},
    {"id": "voice-23", "prompt": "幫我讀取 LINE 訊息"},
    {"id": "voice-24", "prompt": "幫我在 LINE 輸入回覆草稿，內容是我晚點回你"},
    {"id": "voice-25", "prompt": "確認我要送出剛剛那則 LINE 回覆，但送出前請再次確認"},
    {"id": "voice-26", "prompt": "打開 Chrome 設定"},
    {"id": "voice-27", "prompt": "打開下載資料夾裡最新的檔案"},
    {"id": "voice-07", "prompt": "在 YouTube 播放熱血音樂"},
    {"id": "voice-08", "prompt": "幫我搜尋今天房地產新聞"},
    {"id": "voice-09", "prompt": "Chrome 現在開了哪些分頁？"},
    {"id": "voice-10", "prompt": "幫我看這台電腦有哪些軟體可以用"},
    {"id": "voice-11", "prompt": "幫我整理目前電腦狀態"},
    {"id": "voice-12", "prompt": "幫我截圖"},
    {"id": "voice-13", "prompt": "幫我整理成 PDF"},
    {"id": "voice-14", "prompt": "記住我平常使用繁體中文"},
    {"id": "voice-15", "prompt": "你記得我的偏好嗎？"},
    {"id": "voice-16", "prompt": "請你叫我老闆"},
    {"id": "voice-17", "prompt": "停止，不要繼續做"},
    {"id": "voice-18", "prompt": "不是台北，是桃園"},
    {"id": "voice-19", "prompt": "繼續"},
    {"id": "voice-20", "prompt": "幫我匯出診斷包"},
]


TASK_SAMPLE_NAMES = {
    "task_turns",
    "distinct_intents",
    "distinct_routes",
    "task_total_latency_samples",
    "executed_tool_actions",
}

VOICE_SAMPLE_NAMES = {
    "voice_recognitions",
    "voice_stt_latency_samples",
    "tts_start_latency_samples",
}


def contains_mojibake(text: str) -> bool:
    return any(marker in text for marker in MOJIBAKE_MARKERS)


def _missing_rows(scorecard: dict[str, Any]) -> list[dict[str, Any]]:
    requirements = scorecard.get("sample_requirements") or {}
    progress = scorecard.get("sample_progress") or {}
    rows = []
    for name, need in requirements.items():
        try:
            have_i = int(progress.get(name) or 0)
            need_i = int(need or 0)
        except (TypeError, ValueError):
            have_i = 0
            need_i = 0
        if have_i < need_i:
            rows.append({
                "name": name,
                "have": have_i,
                "need": need_i,
                "missing": need_i - have_i,
            })
    return rows


def _slice_prompts(prompts: list[dict[str, str]], count: int, *, offset: int = 0) -> list[dict[str, str]]:
    if not prompts or count <= 0:
        return []
    start = max(0, offset) % len(prompts)
    ordered = prompts[start:] + prompts[:start]
    return ordered[:min(count, len(ordered))]


def _needs_task_prompts(missing: list[dict[str, Any]]) -> bool:
    names = {str(row.get("name") or "") for row in missing}
    return bool(names & TASK_SAMPLE_NAMES)


def _needs_voice_prompts(missing: list[dict[str, Any]]) -> bool:
    names = {str(row.get("name") or "") for row in missing}
    return bool(names & VOICE_SAMPLE_NAMES)


def _priority_actions(missing: list[dict[str, Any]], voice_summary: dict[str, Any]) -> list[str]:
    missing_names = {str(row.get("name") or "") for row in missing}
    actions: list[str] = []
    if "voice_recognitions" in missing_names or "voice_stt_latency_samples" in missing_names:
        actions.append("用實體麥克風收集正式語音樣本，確認說完後文字會快速出現，並記錄 STT 延遲。")
    if "tts_start_latency_samples" in missing_names:
        actions.append("用實體麥克風觸發小言回覆，確認文字出現後會開始朗讀，並記錄 response_to_tts_ms。")
        actions.append("測試新指令打斷朗讀，確認舊語音會停止，只播放最新回覆。")
    failure_rate = voice_summary.get("recognition_failure_rate")
    try:
        high_failure = failure_rate is not None and float(failure_rate) > 0.05
    except (TypeError, ValueError):
        high_failure = False
    if high_failure:
        actions.append("語音辨識失敗率偏高，請先檢查 Windows 麥克風權限、輸入裝置、底噪、回音與雲端 STT 備援狀態。")
    if not actions:
        actions.append("目前樣本數已接近門檻；請刷新 quality report 與 release dashboard 確認 gate 狀態。")
    return actions


def build_session(*, task_count: int = 15, voice_count: int = 15,
                  task_offset: int = 0, voice_offset: int = 0,
                  scorecard: dict[str, Any] | None = None,
                  task_summary: dict[str, Any] | None = None,
                  voice_summary: dict[str, Any] | None = None) -> dict[str, Any]:
    scorecard = scorecard if isinstance(scorecard, dict) else quality_metrics.scorecard()
    task_summary = task_summary if isinstance(task_summary, dict) else quality_metrics.summary()
    voice_summary = voice_summary if isinstance(voice_summary, dict) else latency_metrics.summary()
    missing = _missing_rows(scorecard)
    next_task_prompts = (
        _slice_prompts(TASK_PROMPTS, task_count, offset=task_offset)
        if _needs_task_prompts(missing)
        else []
    )
    next_voice_prompts = (
        _slice_prompts(VOICE_PROMPTS, voice_count, offset=voice_offset)
        if _needs_voice_prompts(missing)
        else []
    )
    return {
        "schema_version": 1,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "purpose": "collect_real_product_quality_samples_for_90_point_gate",
        "quality_gate": {
            "target_score": scorecard.get("target_score", 90),
            "measured_score": scorecard.get("measured_score"),
            "evidence_ready": scorecard.get("evidence_ready"),
            "release_gate_passed": scorecard.get("release_gate_passed"),
            "missing_samples": missing,
        },
        "current_summary": {
            "task_count": task_summary.get("task_count"),
            "task_success_rate": task_summary.get("task_success_rate"),
            "distinct_intents": task_summary.get("distinct_intents"),
            "distinct_routes": task_summary.get("distinct_routes"),
            "voice_recognition_count": voice_summary.get("recognition_count"),
            "voice_failure_rate": voice_summary.get("recognition_failure_rate"),
        },
        "formal_voice_collection": {
            "required_capture_mode": "physical_mic",
            "required_client_mode": "voice_direct",
            "allowed_input": "desktop_orb_native_microphone_only",
            "excluded_inputs": ["typed", "api_speak", "desktop_tts_self_test", "web_tts"],
            "must_measure": [
                "speech_end_to_text_ms",
                "text_to_response_ms",
                "response_to_tts_ms",
            ],
            "note": (
                "正式語音樣本必須由桌面球實體麥克風觸發；文字輸入、API 測試與 TTS self-test "
                "只能當診斷，不能補正式 release gate 樣本。"
            ),
        },
        "collection_rules": [
            "只用真實小言桌面球或本機網頁 UI 測試，不用 mocked tests 假裝實機樣本。",
            "每筆樣本要標記 web、fast、voice_direct 或 remote_relay client mode。",
            "不要記錄原始語音、LINE 內容、帳號、Token、完整路徑或私人對話。",
            "語音樣本必須來自實體麥克風與真實 TTS 回覆；TTS self-test 只能當診斷，不能當正式樣本。",
        ],
        "priority_actions": _priority_actions(missing, voice_summary),
        "next_task_prompts": next_task_prompts,
        "next_voice_prompts": next_voice_prompts,
        "refresh_commands": [
            "python scripts/voice_evidence_preflight.py",
            "python scripts/run_product_quality_session.py --dry-run --max-tasks 10",
            "python scripts/local_operation_field_session.py --dry-run",
            "python scripts/local_operation_field_readiness.py",
            "python scripts/field_quality_readiness.py",
            "python scripts/quality_evidence_audit.py",
            "python scripts/release_dashboard.py",
        ],
        "privacy": "summary_only_no_messages_audio_urls_accounts_paths",
    }


def _markdown(report: dict[str, Any]) -> str:
    gate = report.get("quality_gate") or {}
    lines = [
        "# 小言 AI 實機品質與語音樣本收集 Session",
        "",
        f"- 產生時間：{report.get('generated_at')}",
        f"- 目標分數：{gate.get('target_score')}",
        f"- 目前分數：{gate.get('measured_score')}",
        f"- 證據是否足夠：{gate.get('evidence_ready')}",
        f"- Release gate 是否通過：{gate.get('release_gate_passed')}",
        "",
        "## 缺少的樣本",
    ]
    missing = gate.get("missing_samples") or []
    if missing:
        for row in missing:
            lines.append(
                f"- {row.get('name')}: {row.get('have')} / {row.get('need')}，還缺 {row.get('missing')}"
            )
    else:
        lines.append("- 目前沒有缺少的樣本。")
    formal_voice = report.get("formal_voice_collection") or {}
    if formal_voice:
        lines += [
            "",
            "## 正式語音樣本規則",
            f"- capture mode：`{formal_voice.get('required_capture_mode')}`",
            f"- client mode：`{formal_voice.get('required_client_mode')}`",
            f"- 輸入來源：{formal_voice.get('allowed_input')}",
            f"- 不採計：{', '.join(formal_voice.get('excluded_inputs') or [])}",
            f"- 必測延遲：{', '.join(formal_voice.get('must_measure') or [])}",
            f"- 說明：{formal_voice.get('note')}",
        ]
    lines += ["", "## 下一批文字任務"]
    for item in report.get("next_task_prompts") or []:
        lines.append(f"- [{item.get('id')}] ({item.get('intent')} / {item.get('route')}) {item.get('prompt')}")
    lines += ["", "## 下一批語音任務"]
    for item in report.get("next_voice_prompts") or []:
        lines.append(f"- [{item.get('id')}] {item.get('prompt')}")
    lines += ["", "## 收集規則"]
    for rule in report.get("collection_rules") or []:
        lines.append(f"- {rule}")
    lines += ["", "## 優先處理"]
    for action in report.get("priority_actions") or []:
        lines.append(f"- {action}")
    lines += ["", "## 刷新指令"]
    for cmd in report.get("refresh_commands") or []:
        lines.append(f"- `{cmd}`")
    lines += [
        "",
        "## 隱私",
        f"- {report.get('privacy')}",
        "",
    ]
    return "\n".join(lines)


def _assert_readable(report: dict[str, Any], markdown: str) -> None:
    text = json.dumps(report, ensure_ascii=False) + "\n" + markdown
    if contains_mojibake(text):
        raise ValueError("field_quality_session_contains_mojibake")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-count", type=int, default=15)
    parser.add_argument("--voice-count", type=int, default=15)
    parser.add_argument("--task-offset", type=int, default=0)
    parser.add_argument("--voice-offset", type=int, default=0)
    parser.add_argument("--json-output", default="reports/field-quality-session.json")
    parser.add_argument("--markdown-output", default="reports/field-quality-session.md")
    args = parser.parse_args()

    report = build_session(
        task_count=max(0, args.task_count),
        voice_count=max(0, args.voice_count),
        task_offset=max(0, args.task_offset),
        voice_offset=max(0, args.voice_offset),
    )
    markdown = _markdown(report)
    _assert_readable(report, markdown)
    json_output = Path(args.json_output)
    markdown_output = Path(args.markdown_output)
    if not json_output.is_absolute():
        json_output = ROOT / json_output
    if not markdown_output.is_absolute():
        markdown_output = ROOT / markdown_output
    json_output.parent.mkdir(parents=True, exist_ok=True)
    markdown_output.parent.mkdir(parents=True, exist_ok=True)
    json_output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    markdown_output.write_text(markdown, encoding="utf-8-sig")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
