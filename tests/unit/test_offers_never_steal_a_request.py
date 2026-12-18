# 小言 AI (Xiaoyan AI)
"""An open question of 小言's must never swallow what the owner actually asked for.

Found in review, all three confirmed on the live path:
  - 「用Google查一下今天的天氣」 was read as 「切回原本的大腦」 and the weather was never
    looked up.
  - 「記得買牛奶」 was read as 「yes」 to a drafted flow and SAVED the flow.
  - a pending flow draft made every tier-1 skill ambiguous, so reminders, teaching
    and the calculator all stopped working until the draft was answered.
"""
from __future__ import annotations

import time

from app.agent import brain_switch_intent as bsi
from app.agent import repetition
from app.agent.skills import flow_command


def test_a_sentence_that_asks_for_something_else_is_not_a_brain_command():
    for text in ("用Google查一下今天的天氣", "幫我改用 Google 地圖導航",
                 "幫我把這封 email 改回原本的格式", "用 Google 翻譯這句",
                 "幫我開 Gemini 的網頁"):
        assert bsi.classify(text, offer_pending=True, switch_active=True) is None, text


def test_the_brain_commands_themselves_still_work():
    assert bsi.classify("切回原本的大腦") == bsi.REVERT
    assert bsi.classify("用回 Google") == bsi.REVERT
    assert bsi.classify("改用 OpenAI") == bsi.APPROVE
    assert bsi.classify("切換到 claude") == bsi.APPROVE
    assert bsi.classify("好", offer_pending=True) == bsi.APPROVE


def test_an_answer_is_a_whole_answer_not_a_prefix():
    for text in ("要開瀏覽器", "可以幫我開啟檔案", "好想睡覺", "技能市集在哪",
                 "嗯我在想", "不用開瀏覽器"):
        assert repetition.answer_to_offer(text) == "", text
    for text in ("記得買牛奶", "對面那個", "是的刪掉吧", "要開檔案"):
        assert flow_command._answer_to_draft(text) == "", text
    assert repetition.answer_to_offer("好") == "yes"
    assert flow_command._answer_to_draft("可以") == "yes"


def test_an_unanswered_draft_does_not_claim_other_messages(monkeypatch):
    """The precondition may only claim a message that IS an answer."""
    monkeypatch.setattr("app.flows.compose.propose",
                        lambda goal, name="", provider=None: {
                            "steps": ["讀桌面的成交.xlsx", "算每坪均價"], "reason": ""})
    flow_command.run("建立一個流程叫週報，幫我整理每週的成交資料", "conv-block")

    ctx = {"conversation_id": "conv-block"}
    for other in ("每天早上八點提醒我吃藥", "教你一個技能叫早報，內容是列五則新聞",
                  "幫我算一下貸款 500 萬 利率 2% 20 年"):
        assert flow_command._eligible(other, ctx) is False, other
    assert flow_command._eligible("可以", ctx) is True
    flow_command._DRAFTS.pop("conv-block", None)


def test_a_draft_stops_being_an_open_question(monkeypatch):
    monkeypatch.setattr("app.flows.compose.propose",
                        lambda goal, name="", provider=None: {
                            "steps": ["讀檔案", "做表格"], "reason": ""})
    flow_command.run("建立一個流程叫週報，幫我整理每週的成交資料", "conv-old")
    flow_command._DRAFTS["conv-old"]["at"] = time.time() - flow_command.DRAFT_GOOD_FOR_S - 1

    assert flow_command._open_draft("conv-old") is None
    assert flow_command.run("可以", "conv-old") is None


def test_a_repetition_offer_belongs_to_its_conversation_and_expires(monkeypatch):
    stored: dict = {}
    monkeypatch.setattr("app.db.database.set_setting",
                        lambda k, v: stored.__setitem__(k, v))
    monkeypatch.setattr("app.db.database.get_setting",
                        lambda k, d=None: stored.get(k, d))

    repetition.remember_pending("conv-a", {"example": "檢查大腦", "key": "檢查大腦"})
    assert repetition.pending_offer("conv-a")["example"] == "檢查大腦"
    assert repetition.pending_offer("conv-b") == {}, "another conversation is not it"

    stored[repetition._PENDING_SETTING]["at"] = time.time() - repetition.OFFER_GOOD_FOR_S - 1
    assert repetition.pending_offer("conv-a") == {}, "days later it is not open"
