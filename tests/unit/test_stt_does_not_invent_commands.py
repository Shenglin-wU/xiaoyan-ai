"""「桃園市大溪區 我都沒說 他會自己跳出來?? 檢查底層邏輯 為甚麼會亂跳文字?」

Measured: pure noise sent with the old transcription prompt came back as
「FRIDAY 幫我查一下桃園市楊梅區的實價登錄」 10 times out of 10 - the model built
the likeliest command from the word list, the wake name and one owner's test
places at the front of the list. The prompt now asks whether anyone is speaking
first (「none」 for noise), and the list holds vocabulary, not one person's streets.
"""
from __future__ import annotations

from app.orb import cloud_stt
from app.voice import voice_lexicon, voiceprint


def test_the_prompt_asks_for_speech_before_a_transcript():
    prompt = cloud_stt._prompt("FRIDAY")
    assert "有沒有清楚的人聲" in prompt and "none" in prompt
    assert "只有真的聽到才寫" in prompt
    assert "可能會先叫喚醒名" not in prompt, "an invitation to write the name"


def test_none_is_no_transcript():
    for answer in ("none", "None", "none。", "無"):
        assert cloud_stt._tagged_transcript(answer) == ("", "")
    assert cloud_stt._tagged_transcript("zh-TW|幫我查天氣") == ("zh-TW", "幫我查天氣")


def test_no_one_persons_streets_lead_the_hint():
    snippet = voice_lexicon.stt_entity_prompt_snippet()
    head = snippet.split("：", 1)[1].split("、")[:6]
    assert not {"楊梅", "大溪", "中正路"} & set(head)
    assert "中正路" not in snippet


def test_a_barely_matching_voice_is_not_the_owner():
    # 「FRIDAY 桃園市大溪區」 got through at 0.13-0.16.
    assert voiceprint.STRANGER_BELOW >= 0.2
