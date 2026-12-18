from app.agent import progress
from app.agent import router


def test_concrete_understanding_question_stops_before_execution():
    result = router._understanding_clarification({
        "clarification_required": True,
        "clarify_question": "中正路是在哪一個縣市？",
        "missing_information": ["縣市"],
        "goal": "查詢中正路實價登錄",
        "clarify_reason": "location_city_missing",
    })

    assert result["status"] == progress.NEEDS_USER_ATTENTION
    assert result["friendly_message"] == "中正路是在哪一個縣市？"
    assert result["context_update"]["awaiting_clarification"] is True


def test_high_risk_without_missing_information_stays_with_safety_gate():
    assert router._understanding_clarification({
        "clarification_required": True,
        "clarify_question": "",
        "missing_information": [],
        "risk_level": "high",
    }) is None


def test_named_missing_field_gets_deterministic_question():
    result = router._understanding_clarification({
        "clarification_required": True,
        "missing_information": ["輸出格式"],
    })

    assert "輸出格式" in result["friendly_message"]
