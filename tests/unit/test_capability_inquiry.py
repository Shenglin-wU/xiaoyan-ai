"""META 問句「這個你自己做,還是要上網找 AI?」用 ai_tool_router 大腦本地回答(不走 LLM),
且一般任務句(幫我畫一張圖 / 你會做簡報嗎)不被誤攔,照常進任務路徑。"""
from __future__ import annotations

from app.agent import capability_inquiry as CI


def test_detects_routing_questions():
    for m in ["這個你能自己做還是要上網找 AI？", "作曲你自己會嗎還是要找別的 AI",
              "這要用哪個 AI 做呢", "畫圖是你自己做還是上網找？"]:
        assert CI.is_inquiry(m), m


def test_ignores_plain_tasks_and_greetings():
    # a real task or a plain capability yes/no is NOT a routing meta-question
    for m in ["幫我畫一張圖", "幫我做一份簡報", "你會做簡報嗎", "你好", "幫我寫一首歌", ""]:
        assert not CI.is_inquiry(m), m


def test_detects_general_capability_questions_without_llm():
    for message in ("你可以做什麼", "你能做什麼？", "你有哪些功能"):
        assert CI.is_inquiry(message), message


def test_answer_native_capability():
    a = CI.answer("畫圖是你自己做還是要上網找 AI？")
    assert "自己就能做" in a and "Suno" not in a


def test_answer_music_is_honest_about_what_is_made_here():
    # Instrumental music is made locally (make_music); a sung song is not, and the paid
    # generator stays off - never sent to a web AI either.
    a = CI.answer("作曲是你自己做還是要上網找 AI？")
    assert "純音樂我自己就能" in a and "Gemini" in a
    for web in ("Suno", "Udio", "Runway", "Pika", "Kling"):
        assert web not in a, web


def test_video_generation_is_built_in_since_the_owner_turned_it_on():
    """2026-10-06: 「開放，不用每次問」."""
    a = CI.answer("生成影片是你自己做還是要上網找 AI？")
    assert "自己就能做" in a
    for web in ("Runway", "Pika", "Kling"):
        assert web not in a, web


def test_answer_general_when_no_task():
    a = CI.answer("這個你自己做還是要上網找 AI？")
    assert "內建" in a and "哪一種" in a


def test_router_capability_inquiry_no_loop(monkeypatch):
    from app.agent import router

    def boom(*a, **k):
        raise AssertionError("meta-question must NOT run the agent loop")

    monkeypatch.setattr(router.loop, "run_tool_loop", boom, raising=False)
    env = router.handle_chat("作曲是你自己做還是要上網找 AI？", conversation_id="capq-test")
    assert env["meta"]["reason"] == "capability_inquiry"
    assert "Gemini" in env["friendly_message"]       # a sung song: made by the owner's Gemini app
