"""Each of today's fixes was verified alone. Two stopped working once combined.

Checked before verification rather than during it: run every fix's own case
through the current code at once. 「發出去」 had stopped asking, because a later
change put the remembered home region into the entities of EVERY turn — including
「早安」 — and the clarify rule only fires when nothing was recognised.
"""

from __future__ import annotations

import pytest

from app.agent import ai_tool_router, routine_intent, task_complexity, understanding

CONTEXT = {"user_default_region": "桃園市楊梅區"}


def test_a_remembered_region_completes_a_place_it_does_not_invent_one():
    """It should finish 「楊梅中正路」, not attach itself to 「早安」."""
    assert understanding.understand("早安", CONTEXT)["entities"] == {}
    assert understanding.understand("發出去", CONTEXT)["entities"] == {}

    located = understanding.understand("幫我查楊梅中正路的成交行情", CONTEXT)
    assert located["entities"]["location_text"] == "桃園市楊梅區中正路"


@pytest.mark.parametrize("message", ["今年房市怎麼樣", "幫我用 GPT 問房市", "股市今天如何", "去夜市吃東西"])
def test_房市_is_not_a_city_called_問房市(message):
    """The city pattern is two characters before 市, so 「問房市」 parsed as a city.
    The district rule had excluded these words for years; the city rule never did,
    and both compared whole words when the pattern hands them a longer string."""
    assert not (understanding.understand(message, CONTEXT)["entities"] or {}).get("city")


def test_every_fix_from_today_still_fires():
    assert understanding.understand("發出去", CONTEXT)["clarification_required"] is True
    assert task_complexity.classify(
        "幫我看這則訊息 包裹地址有誤 點 http://bit.ly/x").reason == "scam_check_requested"
    assert task_complexity.classify("把客戶名單匯入 Excel").reason == "bounded_deliverable"
    # Was: declined outright, because nothing could schedule one moment. Now booked
    # as a one-off that retires after firing. What must never happen either way is a
    # daily job the user did not ask for.
    assert routine_intent.classify("下午三點提醒我打電話")["kind"] == "create_once"
    assert ai_tool_router.named_service("幫我用 GPT 問房市")


def test_and_none_of_them_fires_on_a_greeting():
    assert understanding.understand("早安", CONTEXT)["clarification_required"] is False
    assert task_complexity.classify("早安").reason != "scam_check_requested"
    assert routine_intent.classify("早安")["kind"] is None
