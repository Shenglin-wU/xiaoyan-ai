"""Subtitle lines end between two phrases, not merely between two words (2026-10-27).

The demo's shorts read 「第三個坑是只｜看屋況好壞」 and 「如果在簽約｜前沒有預留」: 只/看 and
簽約/前 are separate words, so a word-only rule allowed the break. The language model now
marks phrases (意群) once per text and line breaks prefer them.
"""

from __future__ import annotations

from app.media import motion_graphics as mg
from app.media import video_production as vp
from app.media import zh_words


def _words(text: str, step: float = 0.2):
    return [(i * step, i * step + step, ch) for i, ch in enumerate(text)]


def _marks(text: str, cut_text: str) -> frozenset:
    """Positions of the 「｜」 in `cut_text` as cuts of `text`."""
    cuts, at = set(), 0
    for piece in cut_text.split("｜")[:-1]:
        at += len(piece)
        cuts.add(at)
    assert cut_text.replace("｜", "") == text
    return frozenset(cuts)


def test_a_long_clause_breaks_between_phrases():
    text = "第三個坑是只看屋況好壞"
    words = _marks(text, "第三｜個｜坑｜是｜只｜看｜屋況｜好壞")
    phrases = _marks(text, "第三個坑是｜只看｜屋況好壞")
    lines = [c["text"] for c in mg.karaoke_chunks(_words(text), max_chars=6, max_gap=0.3,
                                                  cuts=words, phrases=phrases)]
    assert "".join(lines) == text
    assert not any(ln.endswith("只") for ln in lines)
    assert lines == ["第三個坑是", "只看屋況好壞"]


def test_without_phrases_the_word_rule_still_holds():
    text = "第三個坑是只看屋況好壞"
    words = _marks(text, "第三｜個｜坑｜是｜只｜看｜屋況｜好壞")
    lines = [c["text"] for c in mg.karaoke_chunks(_words(text), max_chars=6, max_gap=0.3, cuts=words)]
    assert "".join(lines) == text
    assert all(len(ln) <= 7 for ln in lines)


def test_an_opener_is_not_left_at_a_line_end():
    assert mg._opens_next("第三個坑是只") == 1
    assert mg._opens_next("我們都") == 1


def test_narration_lines_use_phrases(monkeypatch):
    text = "如果在簽約前沒有預留足夠的流動資金，交屋時可能會陷入資金周轉不靈的窘境。"
    plain = text.replace("，", "").replace("。", "")
    phrase_text = "如果在簽約前｜沒有預留｜足夠的流動資金，｜交屋時｜可能會陷入｜資金周轉不靈的窘境。"
    monkeypatch.setattr(zh_words, "phrase_boundaries", lambda t: _marks(t, phrase_text) if t == text else None)
    monkeypatch.setattr(zh_words, "boundaries", lambda t: None)
    lines = vp.caption_pieces(text, 9)
    assert "".join(lines).replace("！", "") == plain
    assert "如果在簽約前沒有預留" in lines or "如果在簽約前" in lines
    assert not any(ln.startswith("前") or ln.startswith("留") for ln in lines)


def test_phrases_are_kept_on_disk_and_asked_once(monkeypatch):
    zh_words._PHRASES.clear()
    asked = []
    monkeypatch.setattr(zh_words, "_phrases_by_model", lambda t: asked.append(t) or frozenset({3}))
    assert zh_words.phrase_boundaries("建議一定要預留") == frozenset({3})
    zh_words._PHRASES.clear()
    assert zh_words.phrase_boundaries("建議一定要預留") == frozenset({3})    # from disk
    assert asked == ["建議一定要預留"]


def test_an_unanswered_phrase_reading_is_not_remembered(monkeypatch):
    zh_words._PHRASES.clear()
    monkeypatch.setattr(zh_words, "_phrases_by_model", lambda t: None)
    assert zh_words.phrase_boundaries("另一句沒讀到的話") is None
    assert "另一句沒讀到的話" not in zh_words._PHRASES


def test_a_model_answer_that_changes_the_text_is_refused(monkeypatch):
    monkeypatch.setattr(zh_words, "_ask_light", lambda prompt: "建議｜一定要｜預留款")
    assert zh_words._phrases_by_model("建議一定要預留") is None
    monkeypatch.setattr(zh_words, "_ask_light", lambda prompt: "建議｜一定要預留")
    assert zh_words._phrases_by_model("建議一定要預留") == frozenset({2})
