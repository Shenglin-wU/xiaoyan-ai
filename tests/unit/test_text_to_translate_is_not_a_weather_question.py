"""The material of a transform request is content, not a question.

「幫我把這句翻成英文：今天天氣很好」 was answered by the weather route:
「我找不到「幫我把句翻成英文：很好」這個地點」."""
from __future__ import annotations

from app.agent import weather_direct


def test_a_sentence_to_translate_is_left_to_the_loop():
    for text in ("幫我把這句翻成英文：今天天氣很好", "翻譯：明天台北會下雨嗎",
                 "幫我潤飾這段：今天天氣不錯，適合出門"):
        assert weather_direct.maybe_handle(text, "c") is None, text


def test_a_real_weather_question_is_still_answered_here(monkeypatch):
    from app.tools import registry, results

    monkeypatch.setattr(registry, "dispatch", lambda name, args: results.ok(
        "ok", data={"days": [{"date": "2026-09-25", "condition": "晴", "temp_min": 22,
                              "temp_max": 31, "rain_prob": 0}]}, verified=True))
    env = weather_direct.maybe_handle("今天台北天氣如何", "c")
    assert env is not None and env["meta"]["reason"] == "weather_direct"
