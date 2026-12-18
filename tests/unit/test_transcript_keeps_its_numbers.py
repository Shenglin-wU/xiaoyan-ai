"""A transcript shown to the owner keeps its sentence numbers (owner, 2026-10-20: 1-4做).

Live: the transcript tool numbered the sentences and the model listed them as bullets
with times only, so 「刪掉第 3 句」 had nothing to point at.
"""

from __future__ import annotations

from app.agent.loop import _with_sentence_numbers

SENTENCES = [[1, "像剛剛那一對"], [2, "好，再來一次"], [3, "像剛剛那一對情侶一樣啊"],
             [4, "在登記處面前吵著要分手"], [5, "真的假的？"]]
LIVE_REPLY = ("這支影片總長約 31 秒。\n\n### 逐字稿\n\n"
              "* **[00:01]** 像剛剛那一對 *(NG)*\n"
              "* **[00:01]** 好，再來一次 *(NG)*\n"
              "* **[00:07]** 像剛剛那一對情侶一樣啊\n"
              "* **[00:07]** 在登記處面前吵著要分手\n"
              "* **[00:09]** 真的假的？")


def test_each_listed_sentence_gets_its_number_back():
    out = _with_sentence_numbers(LIVE_REPLY, [{"sentences": SENTENCES}])
    lines = [ln for ln in out.split("\n") if "[00:" in ln]
    assert [ln.split(".")[0] for ln in lines] == ["1", "2", "3", "4", "5"]
    assert lines[2].startswith("3. **[00:07]** 像剛剛那一對情侶一樣啊")
    assert out.startswith("這支影片總長約 31 秒。")


def test_numbers_already_there_are_left_alone():
    reply = "\n".join(f"{n}. [00:0{n}] {t}" for n, t in SENTENCES)
    assert _with_sentence_numbers(reply, [{"sentences": SENTENCES}]) == reply


def test_a_reply_quoting_one_sentence_is_not_touched():
    reply = "剪掉了「好，再來一次」，其他照原樣。"
    assert _with_sentence_numbers(reply, [{"sentences": SENTENCES}]) == reply
    assert _with_sentence_numbers(LIVE_REPLY, []) == LIVE_REPLY


def test_a_number_after_the_time_counts():
    """Live, 2026-10-21: 「1. [00:01.0 - 00:01.3] 1. 像剛剛那一對」 - numbered twice."""
    reply = "\n".join(f"[00:0{n}.0 - 00:0{n}.5] {n}. {t}" for n, t in SENTENCES)
    assert _with_sentence_numbers(reply, [{"sentences": SENTENCES}]) == reply
