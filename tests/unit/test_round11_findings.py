"""Round 11 (live): 「已幫您更正」 with memory unchanged, a taught skill never installed
because a reminder claimed the sentence too, 「把下班提醒這個技能刪掉」 booked as a daily
reminder, and vague requests all answered with the same generic question.
"""

from __future__ import annotations

from app.agent import routine_intent, user_memory, vague_request


def test_a_reply_that_says_memory_changed_is_recognised():
    for said in ("記住了，BOSS，已幫您更正為 3 月 15 日。", "好，我會記得。", "已經幫您從記憶中清除夫人生日的相關紀錄了"):
        assert user_memory.claims_memory_change(said), said
    assert not user_memory.claims_memory_change("台北今天毛毛雨，25 到 33 度。")


def test_managing_a_skill_is_not_a_reminder():
    assert routine_intent.classify("把下班提醒這個技能刪掉").get("kind") is None
    teach = "教你一個技能，叫『下班提醒』，以後我說「下班了」，你就幫我查明天台北的天氣，並提醒我明天早上九點打卡"
    assert routine_intent.classify(teach).get("kind") is None


def test_teaching_a_skill_is_a_skill_operation_not_a_routine():
    from app.agent import task_complexity

    teach = "教你一個技能，叫『下班提醒』，以後我說「下班了」，你就幫我查明天台北的天氣，並提醒我明天早上九點打卡"
    assert task_complexity.classify(teach).reason == "skill_install_or_removal"
    assert task_complexity.classify("每天早上9點提醒我看天氣").reason == "schedule_requested"


def test_the_trigger_is_not_mistaken_for_the_name():
    from app.agent.skills import teach_skill

    parsed = teach_skill.parse_teach(
        "教你一個技能，叫『下班提醒』，以後我說「下班了」，你就幫我查明天台北的天氣，並提醒我明天早上九點打卡")
    assert parsed["name"] == "下班提醒" and parsed["trigger"] == "下班了", parsed


def test_saying_a_taught_trigger_is_work(monkeypatch):
    from app.agent import task_complexity
    from app.skills import runtime, store

    monkeypatch.setattr(store, "list_skills", lambda: [
        {"id": "s1", "name": "下班提醒", "enabled": True, "triggers": ["下班了", "下班提醒"]}])
    assert runtime.triggered_skill("下班了")["id"] == "s1"
    assert task_complexity.classify("下班了").reason == "taught_skill_trigger"
    teach = "教你一個技能，叫『下班提醒』，以後我說「下班了」，你就幫我查明天台北的天氣"
    assert task_complexity.classify(teach).reason == "skill_install_or_removal", "teaching still wins"
    monkeypatch.setattr(store, "list_skills", lambda: [
        {"id": "s2", "name": "x", "enabled": False, "triggers": ["下班了"]}])
    assert runtime.triggered_skill("下班了") is None, "a disabled skill does not fire"


def test_no_time_and_no_repeat_is_asked_not_booked_daily():
    assert routine_intent.classify("提醒我吃藥").get("reason") == "vague_time"
    assert routine_intent.classify("每天早上八點提醒我吃藥").get("kind") == "create_daily"


def test_a_vague_request_is_asked_in_its_own_verb():
    assert "訂什麼" in vague_request.clarify_reply("幫我訂一下")
    assert "改哪一個" in vague_request.clarify_reply("幫我改一下")
    assert "你想要我幫你做什麼" in vague_request.clarify_reply("幫我")
