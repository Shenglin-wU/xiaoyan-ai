from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

PATH = SCRIPTS / "field_quality_session.py"
SPEC = importlib.util.spec_from_file_location("field_quality_session", PATH)
session_mod = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(session_mod)


def _scorecard() -> dict:
    return {
        "target_score": 90,
        "measured_score": None,
        "evidence_ready": False,
        "release_gate_passed": False,
        "sample_requirements": {
            "task_turns": 30,
            "distinct_intents": 5,
            "voice_recognitions": 20,
            "tts_start_latency_samples": 10,
        },
        "sample_progress": {
            "task_turns": 12,
            "distinct_intents": 5,
            "voice_recognitions": 3,
            "tts_start_latency_samples": 0,
        },
    }


def _voice_only_scorecard() -> dict:
    return {
        "target_score": 90,
        "measured_score": None,
        "evidence_ready": False,
        "release_gate_passed": False,
        "sample_requirements": {
            "task_turns": 30,
            "distinct_intents": 5,
            "distinct_routes": 3,
            "task_total_latency_samples": 24,
            "executed_tool_actions": 10,
            "voice_recognitions": 20,
            "tts_start_latency_samples": 10,
        },
        "sample_progress": {
            "task_turns": 30,
            "distinct_intents": 11,
            "distinct_routes": 3,
            "task_total_latency_samples": 30,
            "executed_tool_actions": 16,
            "voice_recognitions": 2,
            "tts_start_latency_samples": 0,
        },
    }


def _all_prompts(report: dict) -> list[str]:
    return [
        item["prompt"]
        for item in report["next_task_prompts"] + report["next_voice_prompts"]
    ]


def test_build_session_reports_missing_samples_and_next_prompts():
    report = session_mod.build_session(
        task_count=3,
        voice_count=2,
        task_offset=1,
        voice_offset=1,
        scorecard=_scorecard(),
        task_summary={"task_count": 12, "distinct_intents": 5, "distinct_routes": 2},
        voice_summary={"recognition_count": 3, "recognition_failure_rate": 0.0},
    )

    missing = {row["name"]: row for row in report["quality_gate"]["missing_samples"]}
    assert missing["task_turns"]["missing"] == 18
    assert "distinct_intents" not in missing
    assert missing["voice_recognitions"]["missing"] == 17
    assert report["next_task_prompts"][0]["id"] == "task-02"
    assert report["next_task_prompts"][0]["prompt"] == "小言，早安"
    assert report["next_voice_prompts"][0]["id"] == "voice-02"
    assert report["next_voice_prompts"][0]["prompt"] == "小言，回我話，今天有什麼事需要我幫忙？"
    assert any("TTS" in item or "朗讀" in item for item in report["priority_actions"])
    assert report["privacy"] == "summary_only_no_messages_audio_urls_accounts_paths"


def test_build_session_omits_task_prompts_when_only_voice_samples_are_missing():
    report = session_mod.build_session(
        task_count=5,
        voice_count=3,
        scorecard=_voice_only_scorecard(),
        task_summary={"task_count": 30, "distinct_intents": 11, "distinct_routes": 3},
        voice_summary={"recognition_count": 2, "recognition_failure_rate": 0.5},
    )

    missing = {row["name"]: row for row in report["quality_gate"]["missing_samples"]}
    assert set(missing) == {"voice_recognitions", "tts_start_latency_samples"}
    assert report["next_task_prompts"] == []
    assert [item["id"] for item in report["next_voice_prompts"]] == [
        "voice-01",
        "voice-02",
        "voice-03",
    ]
    assert any("Windows 麥克風權限" in item for item in report["priority_actions"])
    formal_voice = report["formal_voice_collection"]
    assert formal_voice["required_capture_mode"] == "physical_mic"
    assert formal_voice["required_client_mode"] == "voice_direct"
    assert "desktop_tts_self_test" in formal_voice["excluded_inputs"]
    assert "response_to_tts_ms" in formal_voice["must_measure"]


def test_main_writes_json_and_markdown(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(session_mod.quality_metrics, "scorecard", _scorecard)
    monkeypatch.setattr(session_mod.quality_metrics, "summary", lambda: {"task_count": 12})
    monkeypatch.setattr(session_mod.latency_metrics, "summary", lambda: {"recognition_count": 3})
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "field_quality_session.py",
            "--task-count",
            "1",
            "--voice-count",
            "1",
            "--json-output",
            str(tmp_path / "session.json"),
            "--markdown-output",
            str(tmp_path / "session.md"),
        ],
    )

    assert session_mod.main() == 0

    written = json.loads((tmp_path / "session.json").read_text(encoding="utf-8"))
    assert written["next_task_prompts"][0]["id"] == "task-01"
    assert written["next_task_prompts"][0]["prompt"] == "早安"
    assert written["next_voice_prompts"][0]["prompt"] == "小言，早安"
    markdown = (tmp_path / "session.md").read_text(encoding="utf-8-sig")
    assert "小言 AI 實機品質與語音樣本收集 Session" in markdown
    assert "下一批文字任務" in markdown
    assert "task-01" in capsys.readouterr().out
    assert "python scripts/voice_evidence_preflight.py" in markdown
    assert "python scripts/local_operation_field_session.py --dry-run" in markdown
    assert "python scripts/local_operation_field_readiness.py" in markdown
    assert not session_mod.contains_mojibake(markdown)


def test_quality_session_prompts_are_human_readable_traditional_chinese():
    report = session_mod.build_session(
        task_count=38,
        voice_count=25,
        scorecard=_scorecard(),
        task_summary={},
        voice_summary={},
    )

    prompts = _all_prompts(report)

    assert "在 YouTube 播放熱血音樂" in prompts
    assert "查詢桃園楊梅實價登錄資料" in prompts
    assert "幫我匯出小言診斷包" in prompts
    assert "小言，回我話，今天有什麼事需要我幫忙？" in prompts
    assert "打開 LINE 軟體" in prompts
    assert "打開下載資料夾" in prompts
    assert "幫我讀取目前可見的 LINE 訊息" in prompts
    assert "幫我在 LINE 輸入回覆草稿，內容是我晚點回你" in prompts
    assert "確認我要送出剛剛那則 LINE 回覆，但送出前請再次跟我確認" in prompts
    assert "打開檔案總管" in prompts
    assert "打開桌面資料夾" in prompts
    assert not any(session_mod.contains_mojibake(prompt) for prompt in prompts)


def test_markdown_output_is_readable():
    report = session_mod.build_session(
        task_count=2,
        voice_count=2,
        scorecard=_scorecard(),
        task_summary={},
        voice_summary={},
    )
    markdown = session_mod._markdown(report)

    assert "缺少的樣本" in markdown
    assert "下一批文字任務" in markdown
    assert "下一批語音任務" in markdown
    assert "優先處理" in markdown
    assert not session_mod.contains_mojibake(markdown)


def test_priority_actions_call_out_high_voice_failure_rate():
    report = session_mod.build_session(
        task_count=1,
        voice_count=1,
        scorecard=_scorecard(),
        task_summary={},
        voice_summary={"recognition_count": 3, "recognition_failure_rate": 0.5},
    )

    joined = "\n".join(report["priority_actions"])
    assert "Windows 麥克風權限" in joined
    assert "response_to_tts_ms" in joined


def test_readability_guard_rejects_mojibake():
    assert session_mod.contains_mojibake("???")
    assert session_mod.contains_mojibake("撠?嚗")
    assert not session_mod.contains_mojibake("小言，早安")
