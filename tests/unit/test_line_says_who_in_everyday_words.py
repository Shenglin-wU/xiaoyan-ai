"""A LINE message names who it is for in everyday words.

「用LINE跟媽媽說我晚點到」, 「傳LINE給老婆：今天加班」 and 「幫我在LINE上跟測試聯絡人說測試」 read
only 「LINE + a send verb」: LINE was opened and the owner was told to click into the chat
themselves, with the person and the message right there in the sentence (2026-11-09).
The message still waits for the owner's 「好」 before anything is sent.
"""

from __future__ import annotations

import pytest

from app.agent import direct_local_tasks as d

SENDS = {
    "傳LINE給老婆：今天加班": ("老婆", "今天加班"),
    "LINE 跟小明說明天見": ("小明", "明天見"),
    "用LINE跟媽媽說我晚點到": ("媽媽", "我晚點到"),
    "幫我LINE老婆說今天加班": ("老婆", "今天加班"),
    "幫我傳line給王經理說會議改到三點": ("王經理", "會議改到三點"),
    "用賴跟媽媽說我晚點到": ("媽媽", "我晚點到"),
    "幫我在LINE上跟測試聯絡人說測試": ("測試聯絡人", "測試"),
    "用LINE告訴小明 明天見": ("小明", "明天見"),
    "幫我用LINE傳訊息給測試聯絡人，內容是：測試": ("測試聯絡人", "測試"),
}


@pytest.mark.parametrize("text,expected", list(SENDS.items()))
def test_the_person_and_the_words_reach_the_send_step(monkeypatch, text, expected):
    got = []
    monkeypatch.setattr(d, "_line_prepare", lambda contact, content, cid: got.append((contact, content)) or {"ok": 1})
    monkeypatch.setattr(d.registry, "dispatch", lambda *a, **k: pytest.fail("no desktop action before the question"))
    assert d._line_reply(text, "c") == {"ok": 1}
    assert got == [expected]


@pytest.mark.parametrize("text", ["看一下LINE上跟小明說了什麼", "LINE上跟小明說了哪些事？", "賴先生跟我說明天要看房",
                                  "幫我寫一個跟主管請假的 line 訊息", "LINE 有沒有新訊息"])
def test_reading_and_writing_are_not_sending(text):
    assert d._line_said_to(text) is None


def test_a_word_about_the_message_is_not_a_person(monkeypatch):
    monkeypatch.setattr(d, "_line_prepare", lambda *a: pytest.fail("searched LINE for 「回覆草稿」"))
    assert d._line_reply("幫我在 LINE 輸入回覆草稿，內容是我晚點回你", "c") is d._TO_MODEL
