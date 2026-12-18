"""「念給我聽」: 小言 reads it out itself, all of it.

Another user (reported by the owner, 2026-11-15) asked 小言 to read a long regulation
aloud; it made a WAV file with create_speech and told them to download it and listen.
Two things stood in the way of simply speaking: the audio-file tool described itself as
「用於朗讀、把回覆念出來」, and every spoken reply is cut short on purpose (1-3 sentences on
the server, 360 characters in the orb) because most replies are meant to be read on the
screen. A request to read something aloud is the one time the whole text is meant to be
heard: the model is told to put the text itself in the reply (no file), the server speaks
all of it, and the orb lifts its cut for that reply (meta `read_whole`).
"""
from __future__ import annotations

import re

# 「念給我聽／唸出來／讀給我聽／朗讀」 - not 「做成語音檔／錄成 mp3／配音」, which ask for a file.
_READ_ALOUD_RE = re.compile(r"[念唸讀](?:給我聽|出來|一下|一遍|給我|來聽)|朗讀|讀給我")
_WANTS_A_FILE_RE = re.compile(r"語音檔|音檔|錄成|錄音檔|存成|做成語音|轉成語音|mp3|wav|配音|旁白|下載")

# How much is read in one reply: long enough for a regulation's articles, a letter or a
# chapter; anything longer is read up to here and the rest is said to be on the screen.
MAX_CHARS = 6000

NOTE = ("\n\n（使用者要你把內容念出來：小言會直接用說的念，不要做成語音檔、不要用 create_speech、"
        "不要叫他下載來聽。回覆裡放要念的完整原文（不要摘要，除非他要的是摘要），"
        "不要加開場白或結尾的說明；內容很長也照放，小言會從頭念到尾。）")


def asks_to_read_aloud(message: str) -> bool:
    text = message or ""
    return bool(_READ_ALOUD_RE.search(text)) and not _WANTS_A_FILE_RE.search(text)


def whole(envelope: dict) -> str:
    """Everything the reply holds, as it is to be heard (links / paths / numbers as said)."""
    from app.agent import voice_response_planner as vrp

    old = vrp.READ_WHOLE_CHARS
    try:
        vrp.READ_WHOLE_CHARS = MAX_CHARS
        return vrp.read_whole(envelope)
    finally:
        vrp.READ_WHOLE_CHARS = old
