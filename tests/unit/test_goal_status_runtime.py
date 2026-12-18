from __future__ import annotations

import json


def _write_report(tmp_path, items):
    path = tmp_path / "goal-acceptance-matrix.json"
    path.write_text(json.dumps({
        "all_passed": False,
        "passed_count": sum(1 for item in items if item["passed"]),
        "total_count": len(items),
        "completion_ratio": 0.5,
        "items": items,
        "next_actions": ["請用桌面對話球的實體麥克風再收集樣本。"],
    }, ensure_ascii=False), encoding="utf-8")


def test_goal_status_summarizes_clean_labels_and_next_focus(tmp_path):
    from app.runtime import goal_status

    _write_report(tmp_path, [
        {"key": "skill_marketplace", "passed": True, "validation": "verified_live_cross_user"},
        {
            "key": "realtime_voice",
            "passed": False,
            "validation": "synthetic_and_contract_only",
            "blockers": ["physical_mic_recognition_samples_missing"],
            "evidence": ["reports/voice-evidence-preflight.json"],
        },
        {
            "key": "formal_release_readiness",
            "passed": False,
            "validation": "collect_live_quality_samples",
            "blockers": ["physical_field_matrix"],
        },
    ])

    status = goal_status.summary(reports_dir=tmp_path)

    assert status["all_passed"] is False
    assert status["passed_count"] == 1
    assert status["total_count"] == 3
    assert status["next_focus"]["key"] == "realtime_voice"
    assert status["next_focus"]["label"] == "即時語音、辨識與朗讀"
    assert status["failed_items"][1]["label"] == "正式上線驗收"
    assert "實體麥克風" in status["next_actions"][0]
    assert "user_content" in status["privacy"]


def test_goal_status_handles_missing_report(tmp_path):
    from app.runtime import goal_status

    status = goal_status.summary(reports_dir=tmp_path)

    assert status["report_present"] is False
    assert status["passed_count"] == 0
    assert status["total_count"] == 0
    assert status["failed_items"] == []


def test_runtime_goal_status_endpoint(monkeypatch):
    from app.api import runtime

    monkeypatch.setattr("app.runtime.goal_status.summary", lambda: {
        "all_passed": False,
        "passed_count": 6,
        "total_count": 9,
    })

    out = runtime.runtime_goal_status()

    assert out == {"ok": True, "goal_status": {
        "all_passed": False,
        "passed_count": 6,
        "total_count": 9,
    }}


def test_goal_status_intent_answers_without_llm(monkeypatch):
    from app.agent import router

    monkeypatch.setattr("app.runtime.goal_status.summary", lambda: {
        "all_passed": False,
        "passed_count": 6,
        "total_count": 9,
        "next_focus": {"key": "realtime_voice", "label": "即時語音、辨識與朗讀",
                       "blockers": ["physical_mic_recognition_samples_missing"]},
        "failed_items": [{"key": "realtime_voice", "label": "即時語音、辨識與朗讀"}],
        "next_actions": ["用桌面對話球的實體麥克風收集語音辨識與開始朗讀樣本。"],
    })
    monkeypatch.setattr(router, "select_provider",
                        lambda: (_ for _ in ()).throw(AssertionError("provider should not be selected")))

    out = router.handle_chat("整體進度", "goal-status-router")

    assert out["meta"]["reason"] == "goal_status"
    assert out["meta"]["tool_loop"] is False
    assert "已通過：6/9 項" in out["friendly_message"]
    assert "即時語音、辨識與朗讀" in out["friendly_message"]
    assert out["context_update"]["goal_status"]["next_focus"]["key"] == "realtime_voice"
