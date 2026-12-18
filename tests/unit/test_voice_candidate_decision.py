from app.voice import acceptance


def test_mixed_chinese_english_candidates_reach_one_voice_decision(monkeypatch):
    calls = []
    original = acceptance.decide

    def counted(text, **kwargs):
        calls.append(text)
        return original(text, **kwargs)

    monkeypatch.setattr(acceptance, "decide", counted)
    result = acceptance.decide_candidates(
        [
            {"text": "幫我開 YouTube 播放 lo-fi 音樂", "confidence": 0.72,
             "language": "zh-TW", "source": "relay"},
            {"text": "幫我開 YouTube 播放 low-fi 音樂", "confidence": 0.68,
             "language": "zh", "source": "local"},
        ],
        fallback_text="",
        wake_name="Friday", active_conversation=True, wake_matched=False,
        avg_logprob=-0.7, no_speech_prob=0.1,
    )
    assert result.status == "accepted"
    assert len(calls) == 1
