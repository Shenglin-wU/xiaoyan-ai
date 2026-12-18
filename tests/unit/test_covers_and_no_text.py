"""Covers that read at thumbnail size, and a film with no words when the owner says so.

Owner, 2026-10-11: 「封面設計有點醜 幫我優化」 (a light one-line title, black squares inside
誰, a title over a speaker's hair) and 「影片內有些文字辨識有問題 是否可以讓使用者跟小言說
不要打文字 就不打文字?」.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw

from app.media import cover, text_fx


def test_a_rim_has_no_holes_for_the_shadow_to_show_through():
    im = Image.new("RGBA", (60, 60), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rectangle((10, 10, 50, 50), fill=(255, 255, 255, 255))
    d.rectangle((25, 25, 35, 35), fill=(0, 0, 0, 0))          # a counter inside a character
    solid = text_fx._solid(im)
    assert solid.getpixel((30, 30))[3] == 255
    assert solid.getpixel((2, 2))[3] == 0                     # outside stays clear


def test_a_cover_title_breaks_where_the_writer_or_a_reader_would(monkeypatch):
    monkeypatch.setattr(cover, "_asked_break", lambda text: 0)
    assert cover.cover_lines("猛男穿上女僕裝全場笑翻", 7) == ("猛男穿上女僕裝\n全場笑翻", 7)
    shown, cut = cover.cover_lines("名字要買誰的名字呢?")
    assert shown.endswith("？")                               # Chinese marks, not 「呢?」
    assert cover.cover_lines("開箱影片") == ("開箱影片", 0)      # short stays one line
    monkeypatch.setattr(cover, "_asked_break", lambda text: 5)
    assert cover.cover_lines("這家牛肉麵超好吃")[0] == "這家牛肉麵\n超好吃"


def test_the_title_keeps_off_heads():
    over = cover._on_heads((0, 100, 0, 100), (100, 100), [(0.0, 0.5, 1.0, 0.5)])
    assert abs(over - 0.5) < 1e-6
    assert cover._on_heads((0, 40, 0, 100), (100, 100), [(0.0, 0.5, 1.0, 0.5)]) == 0.0


def test_no_text_takes_every_word_off_the_film_but_keeps_the_cover_title():
    from app.tools import video

    plan = SimpleNamespace(hook_text="", title="尾牙精彩時刻", captions=[object()], auto_captions=True,
                           seen_lines=[{"t": 1}], ending_line="明年見",
                           storyboard=[{"kind": "callout"}, {"kind": "illustration"}, {"kind": "list"}],
                           lower_thirds=[object()])
    said = video._without_words(plan)
    assert plan.captions == [] and plan.title == "" and plan.auto_captions is False
    assert plan.seen_lines == [] and plan.ending_line == "" and plan.lower_thirds == []
    assert [b["kind"] for b in plan.storyboard] == ["illustration"]
    assert plan.hook_text == "尾牙精彩時刻" and "不放任何文字" in said


def test_a_finished_film_handed_back_is_recut_from_its_footage(monkeypatch, tmp_path):
    from app.media import edit_history
    from app.tools import video

    film = tmp_path / "成品.mp4"
    film.write_bytes(b"x")
    entry = {"output": str(film), "name": film.name, "payload": {"clips": [{"path": "原始.mp4"}]}}
    monkeypatch.setattr(edit_history, "load", lambda: [entry])
    monkeypatch.setattr(video, "_readable", lambda p: Path(p) if Path(str(p)).exists() else None)
    assert video._made_by_us({"clips": [{"path": str(film)}]}) is entry
    assert video._made_by_us({"clips": [{"path": str(tmp_path / "別的.mp4")}]}) is None
