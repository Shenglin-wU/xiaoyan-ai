from __future__ import annotations


def _status():
    return {
        "field_acceptance": {
            "all_passed": False,
            "passed_count": 1,
            "total_count": 9,
            "missing_count": 8,
            "missing_checks": [
                {
                    "check_id": "windows_10_clean_install",
                    "label": "Windows 10 clean install",
                    "validation": "record_missing",
                    "record_count": 0,
                },
                {
                    "check_id": "physical_microphone_stt_tts",
                    "label": "Physical microphone",
                    "validation": "record_missing",
                    "record_count": 0,
                },
            ],
        }
    }


def test_field_acceptance_plan_points_to_next_missing_check(monkeypatch):
    from app.runtime import field_acceptance

    monkeypatch.setattr(field_acceptance.release_status, "summary", _status)

    plan = field_acceptance.plan()

    assert plan["ready"] is False
    assert plan["passed_count"] == 1
    assert plan["missing_count"] == 8
    assert plan["next_check"]["check_id"] == "windows_10_clean_install"
    assert plan["next_check"]["label"] == "Windows 10 乾淨電腦安裝，一般使用者權限"
    assert "record_field_acceptance.py" in plan["next_check"]["record_command"]
    assert "<redacted-file>" in plan["next_check"]["record_command"]
    assert "user_content" in plan["privacy"]


def test_runtime_field_acceptance_endpoint(monkeypatch):
    from app.api import runtime

    monkeypatch.setattr("app.runtime.field_acceptance.release_status.summary", _status)

    out = runtime.runtime_field_acceptance_session()

    assert out["ok"] is True
    assert out["field_acceptance"]["next_check"]["check_id"] == "windows_10_clean_install"


def test_field_acceptance_intent_answers_without_llm(monkeypatch):
    from app.agent import router
    from app.runtime import field_acceptance

    monkeypatch.setattr(field_acceptance.release_status, "summary", _status)
    monkeypatch.setattr(router, "select_provider",
                        lambda: (_ for _ in ()).throw(AssertionError("provider should not be selected")))

    out = router.handle_chat("開始實機驗收", "field-acceptance-router")

    assert out["meta"]["reason"] == "field_acceptance_session"
    assert out["meta"]["tool_loop"] is False
    assert "Windows 10 乾淨電腦安裝" in out["friendly_message"]
    assert "record_field_acceptance.py" in out["friendly_message"]
    assert out["context_update"]["field_acceptance"]["next_check"]["check_id"] == "windows_10_clean_install"
