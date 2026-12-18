"""「幫我寫一封開發信給屋主」 opened LINE and hunted for a contact called
「信給屋主，簡短有禮，」.

Asking for a letter is not asking to message anyone, and this one actually touched
the machine: LINE was brought up on the owner's desktop off a misparse. The 發 inside
開發信 matched the send verb, everything before it in the pattern was optional, and a
說 later in the sentence supplied the "content".

This project already has the rule, written for a different character:

    Ambiguous single characters need command shape. Bare 停 as a substring
    cancelled 「幫我寫一份停水通知」. It now matches only as the whole command;
    停水 / 停車 / 停損 are ordinary words.

發 lives inside 開發信, 出發, 發票, 發文, 公告. Same rule, applied where it was missing:
without the word LINE, only an unmistakable send verb counts, and a reply to the
open chat is a command that STARTS with the reply rather than a syllable inside a
noun.
"""

from __future__ import annotations

import pytest

from app.agent import direct_local_tasks

PATTERNS = ("_LINE_REPLY_RE", "_LINE_REPLY_SHORTHAND_RE",
            "_LINE_REPLY_TO_CONTACT_RE", "_CURRENT_CHAT_REPLY_RE")


def _matched_by(message: str) -> list[str]:
    return [name for name in PATTERNS
            if getattr(direct_local_tasks, name).search(message)]


@pytest.mark.parametrize("message", [
    "幫我寫一封開發信給屋主，簡短有禮，說我手上有客戶在找這一區的三房",
    "幫我寫一份出發通知，說明天七點集合",
    "幫我寫一張發票說明",
    "幫我寫一篇貼文，說這間屋況很好",
    "幫我發一份公告，說明天休息",
    "幫我傳一份資料給客戶，說明附件內容",
])
def test_an_ordinary_sentence_never_sends_a_message(message):
    assert _matched_by(message) == [], message


@pytest.mark.parametrize("message", [
    "回他說好",
    "幫我回覆說我晚點到",
    "回覆王先生說我晚點到",
    "LINE 回王先生說我晚點到",
    "傳訊息給王先生說我晚點到",
    "目前這個聊天室回他說好",
])
def test_actually_asking_to_reply_still_works(message):
    assert _matched_by(message), message


def test_the_contact_is_a_name_not_a_clause():
    """It read 「信給屋主，簡短有禮，」 as the person to message."""
    match = direct_local_tasks._LINE_REPLY_TO_CONTACT_RE.search("回覆王先生說我晚點到")
    assert match.group("contact") == "王先生"
    assert direct_local_tasks._LINE_REPLY_TO_CONTACT_RE.search(
        "幫我寫一封開發信給屋主，簡短有禮，說我手上有客戶") is None


def test_a_reply_to_the_open_chat_starts_the_sentence():
    """Every part before the verb was optional, so the verb could sit anywhere."""
    assert direct_local_tasks._CURRENT_CHAT_REPLY_RE.search("回他說好")
    assert direct_local_tasks._CURRENT_CHAT_REPLY_RE.search(
        "剛剛那份報告我回頭再說明") is None
