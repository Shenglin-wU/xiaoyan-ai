"""Picking stand-alone moments of a long talk (AutoClip's idea, app.media.shorts_picker):
the model only proposes; every cut is held to real sentences and a length window."""

from __future__ import annotations

import json

from app.media import shorts_picker as sp

# Forty 4-second sentences: a 160-second talk.
SEGS = [(i * 4.0, i * 4.0 + 3.6, f"第{i + 1}句的內容") for i in range(40)]


def _ask(answer):
    return lambda prompt: json.dumps(answer, ensure_ascii=False)


def test_proposals_are_held_to_sentences_lengths_and_no_overlap():
    answer = {"clips": [
        {"from": 1, "to": 8, "score": 0.9, "hook": "開頭就抓人", "why": "數字", "posts": {"抖音": "看完你就懂 #房市"}},
        {"from": 5, "to": 12, "score": 0.8, "hook": "重疊的", "why": "x"},            # overlaps the first
        {"from": 20, "to": 21, "score": 0.85, "hook": "太短的", "why": "x"},           # grown to 15 s
        {"from": 30, "to": 40, "score": 0.5, "hook": "補位", "why": "x"},
        {"from": 99, "to": 100, "score": 1.0, "hook": "不存在", "why": "x"},          # out of range
    ]}
    got = sp.pick(SEGS, count=3, min_s=15, max_s=60, ask=_ask(answer))
    assert got["ok"]
    hooks = [c["hook"] for c in got["clips"]]
    assert hooks == ["開頭就抓人", "太短的", "補位"]
    first, short, fill = got["clips"]
    assert first["start"] == 0.0 and first["end"] == round(SEGS[7][1] + sp.TAIL_S, 2)
    assert short["end"] - short["start"] >= 15                       # grown with whole sentences
    assert fill.get("backfill") and first["posts"]["抖音"].startswith("看完")


def test_too_long_is_trimmed_to_whole_sentences():
    got = sp.pick(SEGS, count=1, min_s=15, max_s=30,
                  ask=_ask({"clips": [{"from": 1, "to": 30, "score": 0.9, "hook": "長", "why": "x"}]}))
    clip = got["clips"][0]
    assert clip["end"] - clip["start"] <= 30 and clip["to"] < 30


def test_no_model_or_no_speech_is_said_never_guessed():
    assert sp.pick(SEGS, ask=lambda p: None)["reason"] == "no_model"
    assert sp.pick([], ask=_ask({}))["reason"] == "no_speech"
    assert sp.pick(SEGS[:3], ask=_ask({}))["reason"] == "too_short"


def test_heard_subtitles_are_saved_as_srt(tmp_path):
    from app.tools import video

    film = tmp_path / "片.mp4"
    film.write_bytes(b"x")
    srt = video._write_srt(film, [{"start": 0.5, "end": 2.25, "text": "大家好"},
                                  {"start": 61.0, "end": 63.5, "text": "今天去台南"}])
    assert srt == tmp_path / "片.srt"
    text = srt.read_text(encoding="utf-8")
    assert "00:00:00,500 --> 00:00:02,250\n大家好" in text and "00:01:01,000 --> 00:01:03,500" in text
    assert video._write_srt(film, []) is None


def test_neighbouring_sentences_are_not_an_overlap():
    """4-11, 12-23, 24-34 back to back: the breath around each cut made them overlap by
    half a second and only one short was made (2026-10-26)."""
    answer = {"clips": [{"from": 4, "to": 8, "score": 0.85, "hook": "一"},
                        {"from": 9, "to": 13, "score": 0.9, "hook": "二"},
                        {"from": 14, "to": 18, "score": 0.82, "hook": "三"}]}
    got = sp.pick(SEGS, count=3, min_s=15, max_s=60, ask=_ask(answer))
    assert sorted(c["hook"] for c in got["clips"]) == ["一", "三", "二"]
