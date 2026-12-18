"""Handed zero tools, it made things up rather than saying it could not.

Three front-stage questions, three confident wrong answers, one cause:
tool_access_policy classified them as conversation and passed the model no tools
at all, and a provider given none does not degrade gracefully.

  「最近有地震嗎」 → 「最近沒有發生什麼顯著的有感地震喔！大家都平安無事。」
      There had been five, including an M4.3 that afternoon; taiwan_earthquake
      returns them in a second, and the freshness classifier already knew this was
      tier B — nothing asked it.
  「把…複製到剪貼簿」 → 「我目前沒有操作這臺電腦工具的權限」
      It has clipboard_write, exposed and verified.
  「我電腦有裝哪些軟體」 → 「請稍微等我幾秒鐘，我查好後馬上把清單列給你！」
      Nothing ran. desktop_list_apps lists 165.

All three reached is_pure_conversation through intent chat_or_unknown — a
fall-through, which this project's own rule says may never be read as a decision
about what a turn IS.
"""
from __future__ import annotations

from app.agent import task_complexity, task_semantics, tool_access_policy, understanding


def _tools(message: str):
    policy = tool_access_policy.decide(understanding.understand(message, {}))
    return policy["mode"], policy.get("allowed_tools")


def test_a_question_about_today_keeps_its_tools():
    for message in ("最近有地震嗎", "最近房市怎麼樣", "楊梅明天天氣"):
        mode, allowed = _tools(message)
        assert mode != "conversation_only", message
        assert allowed is None or allowed, message


def test_operating_this_computer_keeps_its_tools():
    for message in ("把「楊梅民生街」複製到剪貼簿", "我電腦有裝哪些軟體"):
        assert task_complexity.classify(message).reason == "names_a_computer_operation"
        mode, _ = _tools(message)
        assert mode != "conversation_only", message


def test_conversation_is_still_conversation():
    """The guard must not hand a greeting the whole toolbox."""
    # 「你好，今天過得如何？」 scores tier B on 今天 + a topic and asks about 小言
    # itself; there is nothing to look up, and it must not pull in the toolbox.
    for message in ("你好", "謝謝你的幫忙", "幫我寫一封信",
                    "你好，今天過得如何？", "你最近好嗎"):
        mode, allowed = _tools(message)
        assert mode == "conversation_only", message
        assert allowed == [], message


def test_freshness_is_what_decides_not_a_word_list():
    assert task_semantics.answer_changes_over_time(
        {"original_text": "最近有地震嗎"}) is True
    assert task_semantics.answer_changes_over_time(
        {"original_text": "幫我寫一封信"}) is False
    assert task_semantics.answer_changes_over_time({}) is False
