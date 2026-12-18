"""Location/entity disambiguation tests (work-package A) — the 台北 vs 楊梅 bug."""

from app.agent import context_resolver, entity_resolution, understanding


def test_followup_inherits_city_from_task_state_not_taipei():
    u = understanding.understand("幫我查民生街大樓的均價", context={
        "task_entities": {"city": "桃園市", "district": "楊梅區", "road": "民生街",
                          "lane": "275巷"},
    })
    ents = u["entities"]
    assert ents.get("city") == "桃園市"
    assert ents.get("district") == "楊梅區" and ents.get("road") == "民生街"
    assert "台北" not in (ents.get("location_text") or "")
    assert u["clarification_required"] is False
    assert u["location_source"] == "task_state"


def test_no_context_road_only_asks_one_question():
    u = understanding.understand("幫我查民生街大樓的均價", context={})
    assert u["clarification_required"] is True
    assert u["clarify_reason"] == "location_city_unknown"
    assert "縣市" in (u["clarify_question"] or "")


def test_explicit_city_in_sentence_wins():
    u = understanding.understand("幫我查台中市西區民生街均價", context={
        "task_entities": {"city": "桃園市", "road": "民生街"}})
    assert u["entities"]["city"] == "台中市"
    assert u["location_source"] == "本句"


def test_recent_dialogue_address_is_used():
    res = context_resolver.resolve_entities(
        {"road": "民生街"},
        {"history": [{"role": "user", "content": "我在桃園市楊梅區民生街275巷"},
                     {"role": "assistant", "content": "好的"}]})
    assert res["location"]["city"] == "桃園市"
    assert res["inherited"] is True and not res["needs_clarification"]


def test_resolve_location_priority_and_clarify_flag():
    r = entity_resolution.resolve_location({"road": "民生街"})
    assert r["needs_clarification"] and "民生街" in r["clarify_question"]
    r2 = entity_resolution.resolve_location({"road": "民生街"},
                                            task_entities={"city": "桃園市", "district": "楊梅區"})
    assert not r2["needs_clarification"] and r2["location"]["city"] == "桃園市"
