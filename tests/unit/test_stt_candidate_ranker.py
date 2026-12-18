from app.voice.candidate_ranker import rank_candidates


def test_social_context_reranks_existing_nbest_candidate_only():
    result = rank_candidates([
        {"text": "被吻要怎麼發比較好", "confidence": 0.62, "language": "zh-TW"},
        {"text": "脆文要怎麼發比較好", "confidence": 0.58, "language": "zh-TW"},
    ])
    assert result is not None
    assert result.normalized_transcript == "脆文要怎麼發比較好"
    assert result.correction_reason == "semantic_context_rerank"


def test_real_kiss_sentence_is_never_globally_replaced():
    result = rank_candidates([
        {"text": "電影中男女主角被吻", "confidence": 0.8, "language": "zh-TW"},
    ], context_entities=("Threads",))
    assert result is not None
    assert result.normalized_transcript == "電影中男女主角被吻"


def test_ranker_never_invents_missing_threads_command():
    result = rank_candidates([
        {"text": "文要怎麼發", "confidence": 0.7, "language": "zh-TW"},
    ], context_entities=("Threads", "脆文"))
    assert result is not None
    assert result.normalized_transcript == "文要怎麼發"


def test_ranker_rejects_japanese_and_korean_candidates():
    result = rank_candidates([
        {"text": "こんにちは", "confidence": 0.9, "language": "ja-JP"},
        {"text": "今天天氣如何", "confidence": 0.6, "language": "zh-TW"},
    ])
    assert result is not None
    assert result.normalized_transcript == "今天天氣如何"


def test_ranker_does_not_apply_legacy_command_or_homophone_rewrites():
    result = rank_candidates([
        {"text": "開啟YOUTUBE撥放熱飯音樂", "confidence": 0.8,
         "language": "zh-TW"},
    ])
    assert result is not None
    assert result.normalized_transcript == "開啟YouTube撥放熱飯音樂"
