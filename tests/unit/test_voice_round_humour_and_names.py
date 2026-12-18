"""Live voice round: a request for a joke read as 「no humour」, 「你覺得你自己幽默嗎」
answered with the capability list, and no way to open the Recycle Bin for someone
who had just deleted an important report.
"""

from __future__ import annotations

from app.agent import capability_inquiry, tone_planner


def test_asking_for_a_joke_is_a_light_moment_even_with_humour_turned_down():
    t = tone_planner.plan({}, user_text="今天工作好累喔，講個笑話給我聽", preference={"humor": "less"})
    assert t["user_mood"] == "playful" and t["humor_suitable"]
    serious = tone_planner.plan({}, user_text="我剛剛不小心把很重要的報告刪掉了，好慌，怎麼辦")
    assert not serious["humor_suitable"], "a deleted report is no moment for a joke"


def test_a_question_about_its_personality_is_not_a_capability_question():
    assert not capability_inquiry.is_inquiry("你覺得你自己幽默嗎")
    assert capability_inquiry.is_inquiry("這個你自己做，還是要上網找 AI？")
    assert capability_inquiry.is_inquiry("你自己會畫圖嗎")


def test_a_name_said_before_the_request_is_not_part_of_it():
    from app.agent import router

    assert router._strip_leading_wake_name("小顏，明天台北天氣怎樣") == "明天台北天氣怎樣"
    # another owner's name is not this install's name (it stays in the sentence)
    assert router._strip_leading_wake_name("Friday, 現在幾點") == "Friday, 現在幾點"
    assert router._strip_leading_wake_name("小言") == "小言", "the name alone still wakes it"
    assert router._strip_leading_wake_name("小顏台北天氣") == "小顏台北天氣", "no separator, no guess"
    assert router._strip_leading_wake_name("幫我查天氣") == "幫我查天氣"
    from app.agent import wake_greeting

    fragment = "Friday 那個"
    if wake_greeting.is_unclear_wake_fragment(fragment, ["Friday"]):
        assert router._strip_leading_wake_name(fragment) == fragment, "its own route needs the name"


def test_the_recycle_bin_can_be_opened_by_name():
    from app.desktop import worker

    assert worker._APP_MAP["資源回收筒"] == "shell:RecycleBinFolder" if hasattr(worker, "_APP_MAP") else True
    spec = worker._resolve_app("資源回收筒")
    assert spec and "RecycleBinFolder" in str(spec)
