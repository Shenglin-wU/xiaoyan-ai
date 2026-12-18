"""Editing by what is said: the pure pieces (no video, no Whisper).

「你知道現在用 claude ai 可以剪影片嗎?…我希望可以是跟 claude 一樣的功能」 - an
editor that cuts talk by its words: pauses and 嗯/呃 out, cuts between words,
captions a few words at a time with the spoken one lit, titles and name bars that move.
"""

from __future__ import annotations

from app.media import motion_graphics as mg
from app.media import video_transcript as vt

WORDS = [(0.2, 0.6, "大家"), (0.6, 1.0, "好，"), (1.1, 1.3, "嗯"), (2.5, 3.0, "今天"),
         (3.0, 3.4, "出發。")]


def test_pauses_and_fillers_are_cut_between_words():
    ranges = vt.keep_ranges(WORDS, max_pause=0.5)
    # 大家好 kept with a little air, 嗯 dropped, the 1.4 s silence closed up.
    assert len(ranges) == 2
    assert ranges[0][0] <= 0.2 and 1.0 <= ranges[0][1] < 1.2
    assert 2.3 < ranges[1][0] <= 2.5 and ranges[1][1] >= 3.4
    # Keeping the filler keeps its stretch too.
    kept = vt.keep_ranges(WORDS, max_pause=0.5, drop_fillers=False)
    assert kept[0][1] >= 1.3
    # Only inside the clip asked for.
    assert vt.keep_ranges(WORDS, start=2.0, end=3.2, max_pause=0.5) == [(2.38, 3.2)]


def test_what_counts_as_a_filler():
    assert vt.is_filler("嗯") and vt.is_filler("呃，") and vt.is_filler("um")
    assert not vt.is_filler("然後") and not vt.is_filler("就是")


def test_pauses_are_reported_from_where_the_range_starts():
    assert vt.pauses(WORDS, duration=5.0) == [(1.3, 2.5), (3.4, 5.0)]
    assert vt.pauses(WORDS, begin=0.0, min_gap=0.15) == [(0.0, 0.2), (1.3, 2.5)]


def test_a_line_said_again_is_pointed_out():
    segs = [(0.0, 2.0, "這間店的牛肉湯很好喝"), (2.5, 4.5, "這間店的牛肉湯真的很好喝"),
            (5.0, 7.0, "下一站去安平")]
    again = vt.retakes(segs)
    assert len(again) == 1 and again[0]["start"] == 0.0 and again[0]["again_at"] == 2.5


def test_karaoke_shows_a_few_words_and_lights_the_spoken_one():
    chunks = mg.karaoke_chunks(WORDS, max_chars=8)
    # The pause after 嗯 and the sentence mark both end a chunk.
    assert [c["text"] for c in chunks] == ["大家好嗯", "今天出發"]
    spans = mg.karaoke_spans(chunks)
    assert [s[3] for s in spans[:3]] == [(0, 2), (2, 3), (3, 4)]
    # No holes: each word's span runs until the next word starts.
    assert spans[0][1] == spans[1][0] and spans[1][1] == spans[2][0]
    english = mg.karaoke_chunks([(0, 0.3, "Hello"), (0.3, 0.6, "world")], max_chars=12)
    assert english[0]["text"] == "Hello world"
    assert english[0]["words"][1][:2] == (6, 11)


def test_a_long_run_of_words_is_split():
    many = [(i * 0.3, i * 0.3 + 0.25, "字") for i in range(20)]
    assert all(len(c["text"]) <= 8 for c in mg.karaoke_chunks(many, max_chars=8))


def test_title_moves():
    rise = mg.title_pose("slide_up", 0.0, 3.0, 4)
    assert rise["dy"] > 0 and mg.title_pose("slide_up", 1.0, 3.0, 4)["dy"] < 0.001
    assert mg.title_pose("zoom", 0.0, 3.0, 4)["scale"] < 1.0
    assert mg.title_pose("zoom", 1.0, 3.0, 4)["scale"] == 1.0
    typed = [mg.title_pose("typewriter", t, 3.0, 10)["reveal"] for t in (0.0, 0.3, 2.0)]
    assert typed[0] < typed[1] <= typed[2] == 10
    assert mg.title_pose("fade", 2.99, 3.0, 4)["alpha"] < 0.1


def test_a_name_bar_slides_in_and_out():
    lt = mg.LowerThird("王小明", "店長", start=1.0)
    end = lt.until(30.0)
    assert end == 5.0
    assert mg.lower_third_pose(lt, 1.0, end, 1000)[0] < -400
    assert mg.lower_third_pose(lt, 2.0, end, 1000) == (0, 1.0)
    assert mg.lower_third_pose(lt, 4.99, end, 1000)[0] < 0


def test_words_keep_the_speakers_own_characters():
    """Converted one at a time, 「台」 alone became 「臺」 and the subtitles read 臺南."""
    words = [(0, 0.4, "今天"), (0.4, 0.8, "我们"), (0.8, 1.0, "去"), (1.0, 1.2, "台"), (1.2, 1.4, "南")]
    assert [w for _s, _e, w in vt.hant_words(words)] == ["今天", "我們", "去", "台", "南"]
