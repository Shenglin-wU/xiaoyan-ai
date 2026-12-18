from app.agent import latency_policy, task_semantics, understanding


def test_provider_timeout_tiers_are_fixed_product_policy():
    assert latency_policy.provider_timeout_s({"intent": "open_result"}) == 10.0
    assert latency_policy.provider_timeout_s({"intent": "play_media"}) == 10.0
    assert latency_policy.provider_timeout_s({"intent": "research"}) == 30.0


def test_every_turn_reaching_the_loop_gets_the_work_budget():
    """Conversation is answered before the loop, so nothing here is 「just chat」.

    The old 8s tier was unreachable — greetings and capability questions never get
    that far, and understanding labels the rest `chat_or_unknown` — yet its value
    was handed out by fall-through, killing 「幫我寫一份社區停電通知草稿」 and
    「列出重點、做成一份文件，還要一個簡報大綱」 at ~8.1s with 「想太久」.
    """
    assert latency_policy.provider_timeout_s({"intent": "chat_or_unknown"}) == 20.0
    assert latency_policy.provider_timeout_s({"intent": "creative_generation"}) >= 20.0   # a deliverable: more
    assert latency_policy.provider_timeout_s({"intent": "greeting"}) == 20.0
    assert latency_policy.provider_timeout_s({}) == 20.0


def test_chat_or_unknown_without_action_has_no_computer_tool_surface():
    u = understanding.understand("你好，今天過得如何？")
    assert u["intent"] == "chat_or_unknown"
    assert task_semantics.is_pure_conversation(u) is True


def test_the_pro_model_gets_a_deadline_it_can_meet():
    """「照片按月份整理」 went to gemini-3.1-pro, whose one reply took 16.6s on a good
    run, under a 20-second budget sized for flash. It timed out on the next."""
    assert latency_policy.provider_timeout_s({"intent": "organize"}, model_tier="reasoning") >= 45.0
    assert latency_policy.provider_timeout_s({"intent": "organize"}) == 20.0
    assert latency_policy.provider_timeout_s({"intent": "open_app"}, model_tier="reasoning") >= 45.0


def test_the_reasoning_model_is_recognised():
    from app.agent import model_router

    assert model_router.is_reasoning_model("gemini", model_router._MODELS["gemini"]["reasoning"])
    assert not model_router.is_reasoning_model("gemini", "gemini-3.5-flash")
    assert not model_router.is_reasoning_model("gemini", "")


def test_a_deliverable_written_in_one_call_gets_room():
    # A 2-minute film's script arrives whole inside one function call; 20 s of silence
    # killed it (2026-10-27).
    from app.agent import latency_policy

    for intent in ("edit_video", "compose_document", "creative_generation"):
        assert latency_policy.provider_timeout_s({"intent": intent}) == latency_policy.LONG_WRITING_TIMEOUT_S
    assert latency_policy.provider_timeout_s({"intent": "open_app"}) == latency_policy.DETERMINISTIC_PLANNING_TIMEOUT_S
