"""What a storyboard puts on screen never lands on something else it put there.

Found by reading the frames of a real edit (2026-11-10): a callout was drawn over the list
still up (「center」 and 「chest」 share a strip of the frame and were held as two places), a
second number card over the first (every card was measured as a square half the frame tall,
「landed on words」, and was moved to the top - both of them), and the film was saved as
「新手買房／看屋三步驟_….mp4」 with the title's break mark in its name.
"""

from __future__ import annotations

import pytest
from PIL import Image

from app.media import edit_review
from app.media import html_cards
from app.media import storyboard as sb
from app.media import video_effects as fx


def _words(text, t0=0.0, step=0.2):
    return [(t0 + i * step, t0 + (i + 1) * step, ch) for i, ch in enumerate(text)]


@pytest.fixture()
def cards(tmp_path, monkeypatch):
    """Card frames without Chromium: one wide transparent picture per card."""
    picture = tmp_path / "f000.png"
    Image.new("RGBA", (900, 291), (0, 0, 0, 0)).save(picture)
    monkeypatch.setattr(sb, "_render_cards", lambda beats, accent, font: {id(b): [picture] for b in beats})
    return picture


def _spans(placed, kind="captions"):
    return sorted((round(p.start, 2), round(p.end, 2)) for p in placed[kind])


def test_a_callout_does_not_land_on_the_list_still_up():
    beats = [{"kind": "list", "start": 10.0, "items": ["社區管理", "採光狀況", "停車位"]},
             {"kind": "callout", "start": 13.8, "text": "社區管理"}]
    placed = sb.place(beats, [], 30.0, aspect=9 / 16)
    rows = [c for c in placed["captions"] if "●" in c.text]
    word = next(c for c in placed["captions"] if "●" not in c.text)
    assert placed["placed"] == ["list", "callout"]
    assert max(c.end for c in rows) <= word.start            # the list has left when the word arrives
    assert rows[-1].end - rows[-1].start >= 1.0              # and its last item was up long enough to read


def test_a_second_number_card_waits_for_the_first_to_be_read(cards):
    beats = [{"kind": "stat", "start": 22.0, "value": 1380, "unit": "萬"},
             {"kind": "stat", "start": 22.8, "value": 28, "unit": "萬/坪"}]
    placed = sb.place(beats, [], 30.0, aspect=9 / 16)
    first, second = sorted(placed["stickers"], key=lambda s: s.start)
    assert first.end <= second.start                         # never two cards at once
    assert first.end - first.start >= 1.9                    # the count-up, then a second to read it
    assert 22.8 < second.start <= 22.8 + 1.5                 # the next one waited, not long


def test_two_texts_too_close_to_take_turns_go_to_different_places():
    # The list is still building when the callout is said: neither waits; they must not share a strip.
    beats = [{"kind": "list", "start": 5.0, "items": ["一", "二", "三", "四", "五", "六"], "seconds": 9},
             {"kind": "callout", "start": 5.5, "text": "重點"}]
    placed = sb.place(beats, [], 30.0, aspect=9 / 16)
    row = next(c for c in placed["captions"] if "●" in c.text)
    word = next(c for c in placed["captions"] if "●" not in c.text)
    a, b = sb._TEXT_BANDS[row.position], sb._TEXT_BANDS[word.position]
    assert a[1] <= b[0] or b[1] <= a[0]


def test_center_and_chest_are_one_place_at_a_time():
    board = sb._Board()
    board.take("chest", 1.0, 5.0)
    assert not board.free("center", 2.0, 3.0) and board.free("upper", 2.0, 3.0)
    assert board.free("center", 5.0, 6.0)


def test_a_quote_copied_from_the_transcript_is_found_when_the_script_took_over():
    """The model reads the transcript (「開架13 80萬」) and quotes it; the subtitles then use
    the script's words, where that quote is nowhere."""
    script_words = [(i * 0.2, i * 0.2 + 0.2, ch) for i, ch in enumerate("台南有三家店開價一千三百八十萬")]
    heard = _words("台男有三家店開架") + [(1.6, 2.0, "13"), (2.0, 2.4, "80"), (2.4, 2.6, "萬")]
    beats = [{"kind": "callout", "at": "開架1380萬", "text": "1380 萬"},
             {"kind": "callout", "at": "一千三百八十萬", "text": "開價"}]
    assert sb.place([beats[0]], script_words, 20.0, heard=heard)["placed"] == ["callout"]
    assert sb.place([beats[0]], script_words, 20.0)["missed"] == ["開架1380萬"]
    assert sb.place([beats[1]], script_words, 20.0, heard=heard)["placed"] == ["callout"]   # the script's own words too


def test_a_card_is_measured_by_its_own_shape_and_is_not_moved_onto_another(cards):
    card = fx.Sticker(start=1.0, end=4.0, position="0.50,0.280", size=0.88, animation="none", frames=(cards,))
    x, y, w, h = edit_review.sticker_box(card, 9 / 16)
    assert abs(h - 0.88 * (9 / 16) * 291 / 900) < 1e-6       # a wide strip, not a square
    picture = fx.Sticker(emoji="⭐", start=1.0, end=4.0, position="0.50,0.50", size=0.3)
    assert abs(edit_review.sticker_box(picture, 9 / 16)[3] - 0.3 * 9 / 16) < 1e-6
    # Two pictures on a word at the same moment: the first moves clear, the second is not
    # moved onto it (it is reported instead).
    from types import SimpleNamespace

    from app.media import video_editor as ve

    other = fx.Sticker(emoji="⭐", start=1.0, end=4.0, position="0.50,0.50", size=0.3)
    plan = SimpleNamespace(stickers=[picture, other], effects=[], overlays=[], caption_style="plain",
                           title="", title_seconds=0.0, steady=True, focus=None)
    found = edit_review.plan_review(plan, [ve.Caption("重點", 1.0, 4.0, position="center")], [], 10.0, (1080, 1920))
    assert found["moved"] == [1.0] and found["overlaps"] == [1.0]
    assert picture.position != other.position


def test_the_file_is_not_named_with_the_titles_break_mark():
    from app.tools.video import file_title

    assert file_title("新手買房／看屋三步驟") == "新手買房看屋三步驟"
    assert file_title("猛男穿上女僕裝 ／ 全場直接笑翻") == "猛男穿上女僕裝全場直接笑翻"
    assert file_title("2026/11 尾牙") == "2026/11 尾牙"          # an ordinary slash is the name's own


def test_the_same_card_at_another_moment_is_not_drawn_again(tmp_path, monkeypatch):
    drawn = []

    def fake_draw(kind, data, folder, n, **_kw):
        drawn.append(folder.name)
        folder.mkdir(parents=True, exist_ok=True)
        out = []
        for i in range(n):
            (folder / f"f{i:03d}.png").write_bytes(b"x")
            out.append(folder / f"f{i:03d}.png")
        return out

    monkeypatch.setattr(html_cards, "_draw", fake_draw)
    one = html_cards.render("stat", {"kind": "stat", "value": 1380, "unit": "萬", "at": "一千三百八十萬"}, tmp_path)
    again = html_cards.render("stat", {"kind": "stat", "value": 1380, "unit": "萬", "start": 3.5, "seconds": 4},
                              tmp_path)
    assert one and [p.name for p in one] == [p.name for p in again] and len(drawn) == 1
    html_cards.render("stat", {"value": 1381, "unit": "萬"}, tmp_path)
    assert len(drawn) == 2                                    # other words: another card


def test_old_cards_are_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(html_cards, "_draw", lambda kind, data, folder, n, **_kw: (
        folder.mkdir(parents=True, exist_ok=True) or [folder / "f000.png"]))
    for i in range(6):
        html_cards.render("chapter", {"text": f"第 {i} 段"}, tmp_path)
    assert len(list(tmp_path.glob("card_*"))) == 6
    html_cards._prune(tmp_path, keep=3)
    assert len(list(tmp_path.glob("card_*"))) == 3
