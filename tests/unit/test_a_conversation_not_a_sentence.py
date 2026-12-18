"""Everything today was checked one sentence at a time. A conversation broke it.

Five turns of an ordinary exchange produced 「桃園市那大安區民生街」 — a pointing word
inside a district name, a city that belonged to the previous place, and a road
that was three turns stale. And by the last turn 「發出去」 had stopped asking
again, because inherited entities made every message look like it had named
something.

An address is a hierarchy. Naming a level invalidates everything narrower, and
naming a district refuses the remembered city — a district belongs to one city,
so carrying the previous one over invents a place instead of asking.
"""

from __future__ import annotations

import pytest

from app.agent import understanding
from app.agent.entity_resolution import merge_address
from app.agent.understanding import extract_address

HOME = {"user_default_region": "桃園市楊梅區"}


def _conversation(messages):
    """Run turns, carrying located entities forward the way the router does."""
    task, out = {}, []
    for message in messages:
        context = dict(HOME, task_entities=task)
        result = understanding.understand(message, context)
        entities = result.get("entities") or {}
        if entities.get("location_text"):
            task = {k: v for k, v in entities.items() if k in ("city", "district", "road")}
        out.append((result, entities))
    return out


@pytest.mark.parametrize("message,expected", [
    ("那大安區呢", "大安區"),
    ("這大安區", "大安區"),
    ("換信義區", "信義區"),
    ("大安區", "大安區"),          # a district at end of text was matched by nothing
])
def test_a_pointing_word_is_not_part_of_the_name(message, expected):
    assert extract_address(message).get("district") == expected


def test_a_road_gets_the_same_treatment():
    assert extract_address("那改查大成路").get("road") == "大成路"


def test_naming_a_district_drops_the_previous_road_and_city():
    previous = {"city": "桃園市", "district": "楊梅區", "road": "民生街"}
    merged, _ = merge_address({"district": "大安區"}, previous)
    assert merged == {"district": "大安區"}, "桃園市大安區民生街 is not a place"


def test_naming_only_a_road_still_inherits_the_neighbourhood():
    previous = {"city": "桃園市", "district": "楊梅區", "road": "民生街"}
    merged, _ = merge_address({"road": "大成路"}, previous)
    assert merged["city"] == "桃園市" and merged["district"] == "楊梅區"


def test_the_users_own_district_still_completes_from_memory():
    """Refusing the remembered city everywhere asked a 楊梅 resident which city
    楊梅 is in — the bug this rule was written to stop."""
    result, entities = _conversation(["幫我查楊梅民生街的成交行情"])[0]
    assert result["clarification_required"] is False
    assert entities["location_text"] == "桃園市楊梅區民生街"


def test_switching_district_does_not_borrow_the_old_city():
    turns = _conversation(["幫我查楊梅民生街的成交行情", "那大安區呢", "那改查大成路"])
    assert turns[1][1].get("city") in (None, ""), "大安區 is not in 桃園市"
    assert "桃園市" not in (turns[2][1].get("location_text") or "")


def test_asking_what_to_send_survives_a_located_conversation():
    """Inherited entities are what a previous turn established, not what this one
    said. Judging clarity by the merged set silenced the rule after turn one."""
    turns = _conversation(["幫我查楊梅民生街的成交行情", "把剛剛那些整理成三點", "發出去"])
    assert turns[-1][0]["clarification_required"] is True
    assert "要發什麼" in turns[-1][0]["clarify_question"]
