"""「他回復訊息 語音沒有全部念完」: a short reply is spoken whole, and a long one
still says the question it ends on."""
from __future__ import annotations

from app.agent import voice_response_planner as vrp

REPLY = ("收到，BOSS！我一直在線上待命，隨時聽候您的差遣。有什麼需要我幫忙的嗎？\n\n"
         "我注意到「換工作音樂」你問過 3 次了。要我把它記成一個技能嗎？以後你說一次就好。")


def test_a_short_reply_is_said_whole():
    spoken = vrp.to_speakable(REPLY, max_sentences=2, whole_if_short=True)
    assert "要我把它記成一個技能嗎" in spoken
    assert "以後你說一次就好" in spoken


def test_a_long_reply_still_asks_its_question():
    long_reply = ("今天的行程我整理好了。" + "上午有三個會議，第一個在九點，地點在二樓會議室，記得帶簡報。" * 4
                  + "下午比較空。要我幫你把下午的空檔排成專注時間嗎？")
    spoken = vrp.to_speakable(long_reply, max_sentences=2, whole_if_short=True)
    assert spoken.startswith("今天的行程我整理好了。")
    assert spoken.endswith("要我幫你把下午的空檔排成專注時間嗎？")
    assert len(spoken) < len(long_reply)


def test_a_long_reply_without_a_question_is_still_cut():
    long_reply = "結果如下。" + "這是一段很長的說明，" * 20 + "。最後一句。"
    assert len(vrp.to_speakable(long_reply, max_sentences=2, whole_if_short=True)) < len(long_reply)


def test_the_composer_says_a_finished_short_reply_whole():
    from app.agent import response_composer

    out = response_composer.compose({"status": "done", "friendly_message": REPLY})
    assert "要我把它記成一個技能嗎" in out["speakable_text"]
