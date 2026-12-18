"""「念給我聽」 is read out by 小言 itself, all of it (owner's report, 2026-11-15: another
user's long regulation was made into a WAV file and they were told to download it)."""
from __future__ import annotations

import pytest

from app.agent import read_it_aloud, tool_selection


@pytest.mark.parametrize("said", ["把這條法規念給我聽", "幫我唸出來", "讀給我聽好嗎", "朗讀第三條", "幫我念一下這段"])
def test_reading_aloud_is_asked(said):
    assert read_it_aloud.asks_to_read_aloud(said)


@pytest.mark.parametrize("said", ["把這段做成語音檔", "幫我念出來錄成 mp3", "幫我配音", "唸出來存成音檔給我下載"])
def test_a_file_is_a_file(said):
    assert not read_it_aloud.asks_to_read_aloud(said)


def test_the_whole_text_is_heard_not_a_summary():
    text = "第一條　本法依憲法制定之。" * 60          # ~900 characters, past every usual cut
    env = {"content_blocks": [{"type": "paragraph", "text": text}], "display_text": text}
    heard = read_it_aloud.whole(env)
    assert len(heard) >= len(text) - 5 and "其餘在畫面上" not in heard        # all of it, not 600


def test_reading_aloud_no_longer_brings_the_audio_file_tool():
    assert "media" not in tool_selection.select_families("把這條法規念給我聽", {}, "t")


def test_the_orb_reads_a_marked_reply_whole():
    from app.orb import app as orb

    long = "第一條，本法依憲法制定之。" * 60
    cut = orb._spoken_reply_text({"speakable": long, "meta": {}})
    whole = orb._spoken_reply_text({"speakable": long, "meta": {"read_whole": True}})
    assert "完整內容我放在畫面上" in cut and len(whole) >= len(long) - 5
