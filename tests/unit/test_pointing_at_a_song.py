"""A pointing word is not a song title.

The user was read a list of work-music candidates, then said 「播放這首音樂」. 小言 sent
YouTube the literal keywords 這首音樂 and got nowhere - the same shape as the image
request that produced a file called 呢.png: a deictic taken for the thing itself.

Two situations, two right answers. With a list pending, 這首 means the top one, exactly
as 第一個 does. With nothing to point at, what the user named is still 音樂, which the
vague path already serves by offering a few - pointing at nothing is not a keyword, and
it is not a reason to refuse either.
"""
from __future__ import annotations

from app.agent import understanding
from app.agent.skills.youtube_play import build_target, resolve_pick

CANDIDATES = [
    {"title": "【早晨咖啡廳工作BGM】療癒英文歌單", "video_id": "aaa"},
    {"title": "告白氣球", "video_id": "bbb"},
    {"title": "周杰倫精選", "video_id": "ccc"},
]


def test_pointing_at_a_pending_list_picks_the_top_one():
    for message in ("播放這首音樂", "播這首", "那首再放一次", "播放這部"):
        pick = resolve_pick(message, CANDIDATES)
        assert pick is not None, message
        assert pick["video_id"] == "aaa", message


def test_a_named_title_beats_a_pointing_word():
    # 「播那首告白氣球」 points AND names. The name wins - it is the more specific of
    # the two, and picking the top one instead would play the wrong song.
    assert resolve_pick("播那首告白氣球", CANDIDATES)["video_id"] == "bbb"
    assert resolve_pick("第二個", CANDIDATES)["video_id"] == "bbb"


def test_asking_for_a_different_one_does_not_replay_the_same_one():
    # 換一個 is a negation, not a demonstrative: resolving it to candidates[0] would
    # hand back the very track the user just rejected.
    assert resolve_pick("換一個", CANDIDATES) is None


def test_a_pointing_word_is_never_the_search_term():
    for message in ("播放這首音樂", "播這首歌", "播放這部影片"):
        target = build_target(message)
        assert target is not None, message
        query = target["query"]
        assert not any(query.startswith(d) for d in understanding._DEMONSTRATIVE), query
        assert target["vague"] is True, message
        assert query in ("音樂", "歌", "影片"), query


def test_ordinary_requests_are_untouched():
    assert build_target("播周杰倫")["query"] == "周杰倫"
    assert build_target("播放輕快的工作音樂")["query"] == "輕快的工作音樂"
    assert build_target("播放這首告白氣球")["query"] == "告白氣球"
    assert build_target("列出我桌面的檔案") is None


def test_the_resolver_knows_chinese_measure_words():
    # Only 個 was listed, so every other way of pointing fell through. These are the
    # forms a person actually uses for a song, a film, an article, a listing.
    ctx = {"last_candidates": CANDIDATES}
    for message in ("播放這首音樂", "這部影片", "那篇再看一次", "這間"):
        assert understanding.resolve_implicit_context(message, ctx)["resolved"], message
