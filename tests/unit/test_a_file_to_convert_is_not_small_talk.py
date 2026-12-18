"""「幫我把這支影片轉成 GIF：<path>」 was handed zero tools.

understanding fell through to chat_or_unknown, the classifier to
semantic_response_required, and tool_access_policy read the agreement of two
fall-throughs as 「this is conversation」. The model, with nothing to use, told the
user to open Ezgif themselves. A file path, a link, or 「把 X 轉成 Y」 names work.
"""
from __future__ import annotations

import pytest

from app.agent import task_semantics, tool_access_policy, understanding


def _mode(message: str) -> str:
    u = understanding.understand(message, {})
    u.setdefault("original_text", message)
    return tool_access_policy.decide(u)["mode"]


@pytest.mark.parametrize("message", [
    r"幫我把這支影片轉成 GIF：C:\Users\example\Downloads\clip.mp4",
    "把這張照片去背",
    "幫我把這份簡報轉成 PDF",
    "這個網址在講什麼 https://example.com/news/1",
    "D:/影片/旅行.mp4 幫我剪短",
])
def test_a_sentence_that_carries_work_keeps_its_tools(message):
    assert task_semantics.carries_work(message), message
    assert _mode(message) != "conversation_only", message


@pytest.mark.parametrize("message", [
    "你好", "幫我寫一封信", "你覺得 Gemini 和 Claude 差在哪", "把握當下很重要",
    "早安", "謝謝你的幫忙",
])
def test_conversation_does_not_carry_work(message):
    assert not task_semantics.carries_work(message), message
