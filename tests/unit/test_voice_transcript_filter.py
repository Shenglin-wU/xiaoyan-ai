from app.voice import transcript_filter as f


def test_rejects_empty_filler_and_repeated_noise():
    assert f.assess("", confidence=1.0)["reason"] == "empty_transcript"
    assert f.assess("嗯嗯嗯嗯", confidence=1.0)["reason"] == "likely_background_noise"
    assert f.assess("小言 小言 小言 啊嗯小言", wake_name="小言")["reason"] == "likely_background_noise"


def test_rejects_ui_word_hallucination():
    text = "Friday 開啟 截圖 停止 取消 送出 複製 貼上 發文 搜尋 貼圖"
    assert f.assess(text, confidence=0.9, wake_name="Friday")["reason"] == "likely_background_noise"


def test_rejects_low_confidence_and_incomplete_high_risk():
    assert f.assess("幫我整理資料", confidence=0.2)["reason"] == "low_confidence"
    assert f.assess("幫我發", confidence=0.95)["reason"] == "high_risk_incomplete"


def test_accepts_clear_command():
    assert f.assess("幫我整理資料轉成 PDF", confidence=0.95)["ok"] is True
    assert f.assess("早安", confidence=0.95)["ok"] is True


def test_clear_intent_includes_media_and_file_words():
    for text in ["播放熱血音樂", "開啟 YouTube", "轉成 PDF", "匯出報告", "用 Chrome 查 Gmail"]:
        assert f.has_clear_intent(text), text


def test_normalizes_observed_taiwan_model_homophones_conservatively():
    assert f.normalize_domain_terms("桃園市洋美區中正路石架登陸") == \
        "桃園市楊梅區中正路實價登錄"
    assert f.normalize_domain_terms("查老寶念字") == "查勞保年資"


def test_normalizes_cloud_stt_han_spacing_before_routing():
    assert f.normalize_domain_terms("打 開 YouTube ， 音 樂 。") == "打開 YouTube，音樂。"
    assert f.normalize_domain_terms("取 消") == "取消"
    assert f.normalize_domain_terms("open YouTube and play music") == \
        "open YouTube and play music"


def test_collapses_repeated_command_clauses_but_keeps_distinct_actions():
    assert f.collapse_repeated_command_clauses("然後打開FB，打開FB") == "打開FB"
    assert f.collapse_repeated_command_clauses("幫我打開 FB，打開FB") == "幫我打開 FB"
    assert f.collapse_repeated_command_clauses("打開FB然後打開FB") == "打開FB"
    assert f.collapse_repeated_command_clauses("打開FB打開FB") == "打開FB"
    assert f.collapse_repeated_command_clauses("打開LINE，然後打開FB") == "打開LINE，打開FB"
    assert f.collapse_repeated_command_clauses("打開LINE打開FB") == "打開LINE，打開FB"
    assert f.collapse_repeated_command_clauses("打開下載資料夾") == "打開下載資料夾"
    assert f.collapse_repeated_command_clauses(
        "打開下載資料夾裡的成交報表"
    ) == "打開下載資料夾裡的成交報表"
    assert f.collapse_repeated_command_clauses(
        "打開網站下載報告"
    ) == "打開網站，下載報告"


def test_local_stt_quality_rejects_ambient_hallucination():
    res = f.assess_stt_quality(
        "今天心情好像很舒服所以我要走走",
        avg_logprob=-1.5,
        no_speech_prob=0.76,
        strong_signal=False,
        wake_name="Friday",
    )
    assert res["reason"] == "likely_background_noise"


def test_local_stt_quality_keeps_clear_wake_short_turn():
    res = f.assess_stt_quality(
        "Friday 早安",
        avg_logprob=-1.25,
        no_speech_prob=0.5,
        strong_signal=True,
        wake_name="Friday",
    )
    assert res["ok"] is True


def test_mandarin_compatibility_rejects_english_translation_but_keeps_products():
    rejected = f.mandarin_compatibility(
        "Friday please open YouTube and play energetic music", wake_name="Friday")
    assert rejected["ok"] is False
    assert rejected["reason"] == "likely_english_translation"

    accepted = f.mandarin_compatibility(
        "Friday 幫我開 YouTube 播放熱血音樂", wake_name="Friday")
    assert accepted["ok"] is True


def test_supported_language_gate_allows_tagged_english_and_rejects_japanese_korean():
    english = f.mandarin_compatibility(
        "please open YouTube and play music", language_hint="en")
    assert english["ok"] is True
    assert english["language"] == "en"

    japanese = f.mandarin_compatibility("小言、おはようございます")
    korean = f.mandarin_compatibility("小言 안녕하세요")
    assert japanese["reason"] == "unsupported_stt_language"
    assert korean["reason"] == "unsupported_stt_language"


def test_tagged_single_unknown_english_guess_does_not_replace_mandarin():
    result = f.mandarin_compatibility("Zide", language_hint="en")

    assert result["ok"] is False
    assert result["reason"] == "ambiguous_single_english_guess"


def test_ambiguous_single_english_guess_is_still_rejected():
    result = f.mandarin_compatibility("Friday time", wake_name="Friday")
    assert result["ok"] is False
    assert result["reason"] == "ambiguous_single_english_guess"


def test_stt_quality_rejects_mandarin_translated_to_english():
    res = f.assess_stt_quality(
        "Friday good morning please answer me",
        avg_logprob=0.0,
        no_speech_prob=0.0,
        strong_signal=True,
        wake_name="Friday",
    )
    assert res["reason"] == "likely_english_translation"


def test_stt_quality_accepts_cloud_tagged_english():
    res = f.assess_stt_quality(
        "Friday please open YouTube",
        avg_logprob=0.0,
        no_speech_prob=0.0,
        strong_signal=True,
        wake_name="Friday",
        language_hint="en",
    )
    assert res["ok"] is True


def test_mandarin_text_beats_incorrect_japanese_or_korean_language_hint():
    for hint in ("ja", "ko-KR"):
        result = f.mandarin_compatibility(
            "Friday 幫我打開 YouTube 播放音樂",
            wake_name="Friday",
            language_hint=hint,
        )
        assert result["ok"] is True
        assert result["language"] == "zh-TW"


def test_awake_complete_low_risk_command_survives_pessimistic_laptop_no_speech():
    result = f.assess_stt_quality(
        "Friday 幫我打開 YouTube 播放音樂",
        avg_logprob=-1.45,
        no_speech_prob=0.95,
        strong_signal=True,
        wake_name="Friday",
        language_hint="zh-TW",
    )
    assert result["ok"] is True


def test_pessimistic_no_speech_still_blocks_idle_or_high_risk_audio():
    idle = f.assess_stt_quality(
        "幫我打開 YouTube 播放音樂",
        avg_logprob=-1.45,
        no_speech_prob=0.95,
        strong_signal=False,
        wake_name="Friday",
    )
    high_risk = f.assess_stt_quality(
        "Friday 幫我發布文章",
        avg_logprob=-1.45,
        no_speech_prob=0.95,
        strong_signal=True,
        wake_name="Friday",
    )
    assert idle["reason"] == "likely_silence"
    assert high_risk["reason"] == "likely_silence"


def test_awake_coherent_question_survives_pessimistic_laptop_score():
    result = f.assess_stt_quality(
        "Friday 你有聽到我說話嗎",
        avg_logprob=-1.5,
        no_speech_prob=0.95,
        strong_signal=True,
        wake_name="Friday",
        language_hint="zh-TW",
    )

    assert result["ok"] is True


def test_awake_short_social_turn_survives_pessimistic_laptop_no_speech():
    result = f.assess_stt_quality(
        "Friday 早安",
        avg_logprob=-1.5,
        no_speech_prob=0.97,
        strong_signal=True,
        wake_name="Friday",
        language_hint="zh-TW",
    )

    assert result["ok"] is True


def test_low_client_confidence_keeps_coherent_mandarin_but_not_fragment():
    coherent = f.assess("你有聽到我說話嗎", confidence=0.42, wake_name="Friday")
    fragment = f.assess("時的", confidence=0.42, wake_name="Friday")

    assert coherent["ok"] is True
    assert fragment["reason"] == "low_confidence"
