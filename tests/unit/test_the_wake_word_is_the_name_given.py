"""Named FRIDAY, yet 小言 woke it and it called itself 小言."""
from __future__ import annotations

from app.agent import quick_line
from app.db import database
from app.voice import runtime


def test_the_voice_wake_word_follows_the_assistants_name():
    database.init_db()
    database.set_setting("assistant_nickname", "FRIDAY")
    try:
        assert runtime.settings()["wakeword"] == "FRIDAY"
        from app.voice.stt import gemini_provider
        assert gemini_provider._configured_wake_name() == "FRIDAY"
    finally:
        database.set_setting("assistant_nickname", "小言")


def test_a_line_that_calls_itself_小言_is_not_used_after_a_rename():
    assert quick_line._clean("好，那小言先去旁邊充電。", "FRIDAY") == ""
    assert quick_line._clean("好，FRIDAY 先去旁邊充電。", "FRIDAY") == "好，FRIDAY 先去旁邊充電。"
    assert quick_line._clean("好，小言先去旁邊充電。", "小言") == "好，小言先去旁邊充電。"
