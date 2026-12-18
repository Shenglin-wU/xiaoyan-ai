"""Mistakes said in a talking video are cut, and only where the words really are.

Owner, 2026-10-14: 「是否可以把說話講錯的地方、或是太長不說話的地方自動剪掉?」. The
owner's own clip opens with 「像剛剛那對…好，再一次」 and ends on 「下場可能就會」.
"""

from __future__ import annotations

import json

from app.media import speech_mistakes as sm

SEGS = [[0.62, 2.94, "像剛剛那對...好,再一次"], [2.94, 8.48, "像剛剛那對情侶一樣啊"],
        [8.48, 10.32, "在對出面前,草包要分手"], [28.42, 29.9, "下場可能就會"]]
WORDS = [[0.62, 1.14, "像"], [1.14, 1.32, "剛剛"], [1.32, 1.54, "那"], [1.54, 1.7, "對"],
         [1.7, 2.12, "..."], [2.12, 2.5, "好,"], [2.62, 2.72, "再"], [2.72, 2.94, "一次"],
         [2.94, 3.36, "像"], [6.18, 7.36, "剛剛"], [7.36, 7.54, "那"], [7.54, 7.68, "對"],
         [7.68, 8.0, "情侶"], [8.0, 8.48, "一樣啊"], [28.42, 28.9, "下場"], [28.9, 29.4, "可能"],
         [29.4, 29.9, "就會"]]


def test_a_quote_is_cut_on_the_words_that_say_it():
    assert sm.locate("好,再一次", SEGS[0], WORDS) == (2.12, 2.94)
    assert sm.locate("像剛剛那對...好,再一次", SEGS[0], WORDS) == (0.62, 2.94)   # the whole line
    assert sm.locate("不在這句裡", SEGS[0], WORDS) is None                       # never guessed


def test_the_model_names_the_mistakes_and_only_real_quotes_count():
    answer = {"cut": [{"n": 1, "text": "像剛剛那對...好,再一次", "why": "retake"},
                      {"n": 4, "text": "下場可能就會", "why": "unfinished"},
                      {"n": 3, "text": "編造的句子", "why": "slip"}]}
    got = sm.find(SEGS, WORDS, ask=lambda prompt: json.dumps(answer, ensure_ascii=False))
    assert [(c["start"], c["why"]) for c in got] == [(0.62, "retake"), (28.42, "unfinished")]


def test_cutting_most_of_the_talk_is_refused():
    answer = {"cut": [{"n": i, "text": t, "why": "slip"} for i, (_s, _e, t) in enumerate(SEGS, start=1)]}
    assert sm.find(SEGS, WORDS, ask=lambda p: json.dumps(answer, ensure_ascii=False)) == []


def test_without_a_model_only_a_plain_retake_goes():
    segs = [[0.0, 2.0, "今天要介紹這間房子"], [2.5, 5.0, "今天要介紹這間房子給大家"]]
    words = [[0.0, 2.0, "今天要介紹這間房子"], [2.5, 5.0, "今天要介紹這間房子給大家"]]
    got = sm.find(segs, words, ask=lambda p: None)
    assert [(c["start"], c["end"], c["why"]) for c in got] == [(0.0, 2.0, "retake")]


def test_cuts_come_out_of_the_kept_ranges():
    assert sm.without([(0.0, 10.0)], [{"start": 2.0, "end": 3.0}]) == [(0.0, 2.0), (3.0, 10.0)]
    assert sm.without([(0.0, 10.0)], [{"start": 0.0, "end": 9.9}]) == []
