from app.voice import transcript_filter


def test_lexicon_match_count_prefers_longest_non_nested_terms():
    count = transcript_filter.lexicon_match_count("幫我查楊梅中正路實價登錄並整理成 PDF")

    assert 3 <= count <= 4


def test_lexicon_match_count_does_not_treat_arbitrary_text_as_domain_match():
    assert transcript_filter.lexicon_match_count("這是一段沒有明確任務的普通句子") == 0
