"""「他不懂使用者的指令是否會回問?」 — it did not.

should_clarify fired for high risk and for a road with no city, and for nothing
else. The rule that was meant to catch 「required info is genuinely missing」
required missing_information to be non-empty — and that list is empty precisely
when nothing was understood. An absence of recognised requirements read as
nothing missing, which is the fall-through-as-decision rule this repo documents.

「發出去」 arrived as intent=publish_content, confidence 0.7, zero entities: it knew
the verb and had no idea what to publish, and proceeded.
"""

from __future__ import annotations

import pytest

from app.agent import understanding


@pytest.mark.parametrize("message,expected_in_question", [
    ("發出去", "要發什麼"),
    ("幫我整理", "要整理什麼"),
    ("幫我弄一下那個", "對象"),
    ("把它處理掉", "對象"),
])
def test_an_action_with_no_object_is_asked_about(message, expected_in_question):
    result = understanding.understand(message, {})
    assert result["clarification_required"] is True, message
    assert expected_in_question in (result["clarify_question"] or ""), message


def test_the_question_is_answerable_in_one_word():
    """Not 「請換個說法」 — it asks in the user's own verb."""
    question = understanding.understand("發出去", {})["clarify_question"]
    assert "換個說法" not in question
    assert "?" in question or "？" in question


@pytest.mark.parametrize("message", [
    "幫我查台灣 2026 房市趨勢",
    "把桌面的截圖分類",
    "幫我用 GPT 問房市",
    "屋況速記：桃園楊梅，1280萬",
    "早安",
])
def test_a_clear_instruction_is_not_interrupted_with_a_question(message):
    """Having no entities is not the test — 「幫我查台灣 2026 房市趨勢」 has none
    either and is perfectly clear. What separates them is whether anything is left
    after the courtesy, the pointing words, and the verb."""
    assert understanding.understand(message, {})["clarification_required"] is False, message


def test_high_risk_still_asks_regardless():
    assert understanding.understand("把檔案刪掉", {})["clarification_required"] is True


def test_a_road_without_a_city_still_gets_its_own_question():
    result = understanding.understand("幫我查民生街均價", {})
    assert result["clarification_required"] is True
    assert "縣市" in (result["clarify_question"] or "")
