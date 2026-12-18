"""Owner, 2026-11-15: 「我要他做 ppt 他只有一種風格，我要他做任何風格他只有小言風格」, then
「不要寫死板型，小言要會動腦，API 要能真實協作」.

Every deck was navy / blue / cyan with the same rings on its cover. There is no built-in
look now: the model writes the deck's `design` and the engine draws it, keeps it readable,
and makes a look of the deck's own when none was written.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from pptx import Presentation
from pptx.util import Inches

from app.tools import slide_design, slide_look

SLIDES = [
    {"title": "為什麼找我", "layout": "cards", "bullets": ["在地：12 年", "把關：產權", "媒合：買方"]},
    {"title": "成交", "layout": "stats", "bullets": ["筆數：38 筆", "去化：47 天"]},
    {"title": "流程", "bullets": ["現勘", "估價", "曝光", "簽約", "過戶"]},
]


def _build(tmp_path, design, name="d.pptx", title="楊梅土地買賣說明", slides=SLIDES):
    path = Path(tmp_path) / name
    built = slide_design.build(title, "副標", slides, path, design=design)
    return built, Presentation(str(path))


def _bg(slide) -> str:
    return str(slide.background.fill.fore_color.rgb)


def _colours(prs) -> set:
    found = set()
    for slide in prs.slides:
        for shape in slide.shapes:
            try:
                if shape.fill.type is not None:
                    found.add(str(shape.fill.fore_color.rgb))
            except Exception:  # noqa: BLE001
                pass
    return found


def _fonts(prs) -> set:
    return {run.font.name for slide in prs.slides for shape in slide.shapes if shape.has_text_frame
            for p in shape.text_frame.paragraphs for run in p.runs}


GOLD = {"concept": "黑底金字", "colors": {"background": "#111111", "primary": "#C9A227", "accent": "#E8D08A"},
        "fonts": {"title": "明體", "body": "細黑"}, "title": {"mark": "underline"},
        "shape": {"corner": 0, "style": "outline"}, "bullet": "dash"}
PINK = {"concept": "粉嫩", "colors": {"background": "#FFF7F0", "primary": "#FF7A9C", "accent": "#FFC93C"},
        "fonts": {"title": "粗黑", "body": "圓體"}, "title": {"mark": "dot"},
        "shape": {"corner": 0.3, "style": "fill"}, "bullet": "check",
        "decorations": [{"shape": "ellipse", "x": 80, "y": -10, "w": 30, "h": 50, "color": "accent", "opacity": 60}]}


def test_the_deck_is_drawn_in_the_design_that_was_written(tmp_path):
    built, gold = _build(tmp_path, GOLD, "gold.pptx")
    _b, pink = _build(tmp_path, PINK, "pink.pptx")
    assert built["design"]["given"] and built["design"]["concept"] == "黑底金字"
    assert _bg(gold.slides[1]) == "111111" and _bg(pink.slides[1]) == "FFF7F0"
    assert "PMingLiU" in _fonts(gold) and "PMingLiU" not in _fonts(pink)
    assert "FF7A9C" in _colours(pink) and "FF7A9C" not in _colours(gold)
    # Nothing of the old fixed look is left in either.
    for prs in (gold, pink):
        assert not {"0B1F3A", "1E6FE0", "4FC3F7"} & (_colours(prs) | {_bg(s) for s in prs.slides})


def test_the_decorations_are_on_the_page(tmp_path):
    _b, pink = _build(tmp_path, PINK)
    cover_shapes = [s for s in pink.slides[0].shapes if not s.has_text_frame or not s.text_frame.text]
    assert any(str(getattr(s.fill.fore_color, "rgb", "")) == "FFC93C" for s in cover_shapes if s.fill.type is not None)


def test_text_that_could_not_be_read_is_put_right_and_said(tmp_path):
    built, prs = _build(tmp_path, {"colors": {"background": "#FFFFFF", "text": "#FFFFF0", "primary": "#FFFBEA"}})
    assert any("不夠清楚" in note for note in built["design"]["notes"])
    look = slide_look.parse({"colors": {"background": "#FFFFFF", "text": "#FFFFF0", "primary": "#FFFBEA"}})
    assert slide_look.contrast(look.text, look.bg) >= 4.5
    assert slide_look.contrast(look.title_color, look.bg) >= 3.0
    assert slide_look.contrast(look.on_primary, look.primary) >= 4.5


def test_three_colours_are_a_whole_design():
    look = slide_look.parse({"colors": {"background": "#0E1A2B", "primary": "#5AB0FF", "accent": "#FFB000"}})
    assert slide_look.is_dark(look.bg) and slide_look.contrast(look.text, look.bg) >= 4.5
    assert look.surface != look.bg and len(look.palette) >= 5 and look.given


def test_with_no_design_each_deck_still_gets_its_own_look(tmp_path):
    a, _p = _build(tmp_path, None, "a.pptx", title="楊梅土地買賣說明")
    b, _p = _build(tmp_path, None, "b.pptx", title="親子園遊會活動企劃")
    again, _p = _build(tmp_path, None, "c.pptx", title="楊梅土地買賣說明")
    assert not a["design"]["given"]
    assert a["design"]["summary"] != b["design"]["summary"]        # two decks, two looks
    assert a["design"]["summary"] == again["design"]["summary"]    # the same deck, the same look
    looks = {slide_look.describe(slide_look.parse(None, f"deck {i}")) for i in range(12)}
    assert len(looks) >= 10


def test_a_title_on_a_band_lies_over_its_band(tmp_path):
    """The placeholder exists before anything is drawn: the band hid the title."""
    _b, prs = _build(tmp_path, {"colors": {"background": "#FFFFFF", "primary": "#111111", "accent": "#E4002B"},
                                "title": {"mark": "band"}})
    slide = prs.slides[1]
    order = [s.shape_id for s in slide.shapes]
    band = next(s for s in slide.shapes if not s.has_text_frame or (s.width > Inches(13) and not s.text_frame.text))
    assert order.index(slide.shapes.title.shape_id) > order.index(band.shape_id)
    assert str(slide.shapes.title.text_frame.paragraphs[0].runs[0].font.color.rgb) == "FFFFFF"


def test_new_layouts_quote_big_contact(tmp_path):
    slides = [{"title": "一句話", "layout": "quote", "text": "土地不會說話，但價格會。", "by": "王先生"},
              {"title": "去化", "layout": "big", "text": "47 天", "caption": "平均成交天數"},
              {"title": "聯絡我", "layout": "contact", "bullets": ["電話：0912-345-678", "LINE：@land888"]}]
    built, prs = _build(tmp_path, GOLD, slides=slides)
    assert built["layouts"] == ["quote", "big", "contact"]
    words = lambda s: " ".join(sh.text_frame.text for sh in s.shapes if sh.has_text_frame)  # noqa: E731
    assert "土地不會說話" in words(prs.slides[1]) and "王先生" in words(prs.slides[1])
    assert "47 天" in words(prs.slides[2])
    contact = words(prs.slides[3])
    assert "0912-345-678" in contact and "放照片" in contact and "放 QR Code" in contact   # boxes to fill


def test_a_slide_the_model_lays_out_itself(tmp_path):
    long_text = "這是一段很長很長的說明文字，" * 6
    slides = [{"title": "自由排版", "layout": "canvas", "elements": [
        {"type": "shape", "shape": "ellipse", "x": 60, "y": 10, "w": 30, "h": 50, "fill": "accent", "opacity": 40},
        {"type": "text", "x": 8, "y": 30, "w": 40, "h": 14, "text": "一塊地的三個問題", "size": 40, "bold": True},
        {"type": "text", "x": 8, "y": 50, "w": 30, "h": 10, "text": long_text, "size": 36},
        {"type": "text", "x": 55, "y": 70, "w": 30, "h": 12, "text": "白字白底", "color": "#FFFFFF", "fill": "#FFFFFF"},
        {"type": "image", "x": 70, "y": 60, "w": 20, "h": 30, "label": "放地籍圖"}]}]
    built, prs = _build(tmp_path, PINK, slides=slides)
    assert built["layouts"] == ["canvas"]
    slide = prs.slides[1]
    runs = {p.runs[0].text: p.runs[0].font for sh in slide.shapes if sh.has_text_frame
            for p in sh.text_frame.paragraphs if p.runs}
    assert runs["一塊地的三個問題"].size.pt == 40
    assert runs[long_text].size.pt < 36                         # shrunk until it fits its box
    assert str(runs["白字白底"].color.rgb) != "FFFFFF"            # readable on what it stands on
    assert "放地籍圖" in runs


@pytest.mark.parametrize("font,name", [("明體", "PMingLiU"), ("楷體", "DFKai-SB"), ("Noto Sans TC", "Noto Sans TC")])
def test_a_typeface_is_a_role_or_any_font_name(font, name):
    assert slide_look.parse({"fonts": {"title": font}}).title_font == name


def test_the_tool_passes_the_design_and_says_what_was_drawn(tmp_path, monkeypatch):
    from app.tools import office

    monkeypatch.setattr(office, "_office_target", lambda payload, title, ext: Path(tmp_path) / "tool.pptx")
    out = office._create_presentation({"title": "土地", "slides": SLIDES, "design": GOLD})
    assert out.success and "黑底金字" in out.summary and out.data["design"]["given"]
    plain = office._create_presentation({"title": "土地", "slides": SLIDES})
    assert plain.success and "沒有給 design" in plain.summary       # the model is told to design the next one
    assert office._m_presentation({"title": "t", "slides": [], "design": GOLD})["design"] is GOLD


def test_points_written_under_another_name_are_still_the_slides_points(tmp_path):
    """A cards slide whose content came as `cards: [{title, text}]` was one empty card."""
    slides = [{"title": "三大亮點", "layout": "cards",
               "cards": [{"title": "趣味競賽", "text": "親子兩人三腳"}, {"title": "闖關", "text": "集章換獎品"}]},
              {"title": "空的", "layout": "cards"}]
    _b, prs = _build(tmp_path, PINK, slides=slides)
    words = " ".join(sh.text_frame.text for sh in prs.slides[1].shapes if sh.has_text_frame)
    assert "趣味競賽" in words and "親子兩人三腳" in words and "集章換獎品" in words
    empty = [sh for sh in prs.slides[2].shapes if sh.has_text_frame and sh.text_frame.text == "01"]
    assert empty == []
