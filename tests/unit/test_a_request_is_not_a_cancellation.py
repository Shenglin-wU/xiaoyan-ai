"""Two live probes, both answered by refusing to do the work.

「幫我寫一篇楊梅民生街大樓的Facebook貼文，先給我看不要發」 was answered 「已停止發布。
文章內容目前還保留著」 — with no task running and nothing ever written. The cancel cue
was matched anywhere in the sentence, so a CONSTRAINT on work still to be done (write
it, show me, do not publish) read as a cancellation of work in flight.

「幫我做一份楊梅區三房中古屋的行情簡表」 was answered 「你說的一份楊梅區是指哪個縣市呢？」.
The address pattern takes up to four characters before 區, so the quantifier came with
it and the reply asked which city 一份楊梅區 was in.
"""
from __future__ import annotations

from app.agent import interrupt_intent, understanding


def test_commissioning_work_is_not_an_interrupt():
    for message in ("幫我寫一篇楊梅民生街大樓的Facebook貼文，先給我看不要發",
                    "寫好先給我看，不要發出去",
                    "幫我整理一份資料，先不要發"):
        assert interrupt_intent.classify(message)["is_interrupt"] is False, message


def test_a_bare_command_still_stops_everything():
    for message, kind in (("停", "cancel"), ("取消", "cancel"), ("先不要發", "cancel"),
                          ("不要發", "cancel"), ("算了不要了", "cancel"),
                          ("等一下", "pause"), ("先暫停", "pause")):
        assert interrupt_intent.classify(message)["kind"] == kind, message


def test_correcting_and_constraining_still_reach_the_channel():
    assert interrupt_intent.classify("是楊梅不是台北")["kind"] == "correct"
    assert interrupt_intent.classify("不要開瀏覽器")["kind"] == "constrain"


def test_a_quantifier_is_not_part_of_the_place():
    assert understanding.extract_address("幫我做一份楊梅區三房中古屋的行情簡表") == {
        "district": "楊梅區", "location_text": "楊梅區"}
    assert understanding.extract_address("幫我做兩份三峽區的表")["district"] == "三峽區"
    assert understanding.extract_address("那大安區呢")["district"] == "大安區"


def test_a_road_that_starts_with_a_number_survives():
    # 一心路 in 高雄 is a real street; 一 is only noise in front of a measure word.
    assert understanding.extract_address("幫我查一心路的行情")["road"] == "一心路"


def test_a_district_that_names_its_own_city_is_not_questioned():
    """「你說的楊梅區是指哪個縣市呢？」 for a district that exists in exactly one city is
    friction, not care. Only the handful that genuinely collide need the question."""
    from app.agent import entity_resolution

    for district in ("楊梅區", "中壢區", "龜山區", "板橋區"):
        assert entity_resolution.resolve_location(
            {"district": district})["needs_clarification"] is False, district


def test_a_district_shared_by_two_cities_still_asks():
    from app.agent import entity_resolution

    for district in ("中山區", "信義區", "大安區", "東區", "北區"):
        assert entity_resolution.resolve_location(
            {"district": district})["needs_clarification"] is True, district


def test_a_road_alone_still_asks():
    """A street name repeats in every city, so guessing one would be unsafe."""
    from app.agent import entity_resolution

    assert entity_resolution.resolve_location(
        {"road": "中山路"})["needs_clarification"] is True
