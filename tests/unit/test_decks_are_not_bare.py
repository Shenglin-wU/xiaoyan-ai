"""Owner, 2026-11-15, on three decks the installed 0.1.99 made one after another (20, 20
and 18 pages): 「還是很醜 很敷衍 背景很單調 也沒有趨勢圖分析等等…大部分還是文字」.

The installed log: asked for a deck on the property market 「in a company's style」, the
model looked nothing up, looked for no logo (its first guess at the brand's colour was
green), described no picture and went straight to the tool; the release only SAID a deck
was mostly text after saving it. One redo failed with PermissionError because the deck it
was to replace was open.

* A deck that is nearly all text, or about how something is going with no chart, is sent
  back once (test_a_style_is_a_composition covers that rule).
* Pages are not bare: background art when the design names none; pictures drawn for the
  cover, chapter pages and picture slides.
* A deck that is open is not written over.
"""
from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.util import Inches

from app.tools import deck_pictures, office, slide_design, slide_look

W = Inches(13.333)
POINTS = {"title": "買方在意什麼", "layout": "cards",
          "bullets": ["總價：先看負擔得起的月付金，再回頭挑坪數與屋齡", "地段：通勤三十分鐘內、生活機能走路可到",
                      "屋況：不想再花大錢整理，寧可買新一點"]}
PLAIN = {"colors": {"background": "#FFFFFF", "primary": "#12284C", "accent": "#F08A24"}}
BASE = dict(PLAIN, decorations=[])


def _build(tmp_path, design, slides, name="d.pptx", title="房地產市場趨勢與策略"):
    path = tmp_path / name
    built = slide_design.build(title, "2026 年度分析", slides, path, design=design)
    return built, Presentation(str(path))


def _texts(slide) -> list:
    return [s.text_frame.text for s in slide.shapes if s.has_text_frame and s.text_frame.text]


def _run(tmp_path, monkeypatch, slides, design=None, title="市場分析"):
    monkeypatch.setattr(office, "_office_target", lambda payload, title, ext: Path(tmp_path) / "t.pptx")
    return office._create_presentation({"title": title, "slides": slides, "design": design})


def _picture_file(tmp_path, name="p.jpg", size=(1200, 800)):
    path = tmp_path / name
    Image.new("RGB", size, (90, 140, 190)).save(path)
    return str(path)


def _logo(tmp_path) -> str:
    img = Image.new("RGBA", (900, 220), (255, 255, 255, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((10, 10, 210, 210), fill=(200, 49, 66, 255))
    for i in range(5):
        d.rectangle((260 + i * 125, 40, 360 + i * 125, 180), fill=(50, 50, 50, 255))
    path = tmp_path / "logo.png"
    img.save(path)
    return str(path)


# ── background art ───────────────────────────────────────────────────────────

def test_a_design_that_names_no_decorations_still_gets_a_page_that_is_not_bare():
    look = slide_look.parse(PLAIN, "房地產市場趨勢")
    assert look.art and {d["on"] for d in look.decorations} >= {"cover", "content", "section"}
    for d in look.decorations:
        if d["on"] == "content":                 # in a corner or along an edge, never under the words
            assert d["x"] >= 78 or d["y"] >= 85
    kinds = {tuple(sorted((d["shape"], d["on"]) for d in slide_look.parse(PLAIN, f"第 {i} 份").decorations))
             for i in range(30)}
    assert len(kinds) >= 4                        # not one motif for every deck
    assert not slide_look.parse(dict(PLAIN, decorations=[]), "x").decorations      # none, on purpose
    written = slide_look.parse(dict(PLAIN, decorations=[{"shape": "ellipse", "x": 80, "y": 0, "w": 20, "h": 30}]), "x")
    assert len(written.decorations) == 1 and not written.art


def test_the_art_is_on_the_pages(tmp_path):
    _b, bare = _build(tmp_path, BASE, [POINTS], "bare.pptx")
    _b, drawn = _build(tmp_path, PLAIN, [POINTS], "art.pptx")
    assert len(drawn.slides[1].shapes) > len(bare.slides[1].shapes)
    assert len(drawn.slides[0].shapes) > len(bare.slides[0].shapes)


def test_a_line_drawn_through_the_title_goes_under_it(tmp_path):
    design = dict(PLAIN, decorations=[{"shape": "line", "x": 0, "y": 11, "w": 100, "h": 0.4, "color": "accent"}])
    _b, prs = _build(tmp_path, design, [POINTS])
    slide = prs.slides[1]
    title = slide.shapes.title
    line = [s for s in slide.shapes if s.shape_type == 1 and s.width > Inches(13) and s.height < Inches(0.1)][0]
    assert line.top >= title.top + title.height - Inches(0.05)


# ── pictures ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("cover", slide_look.COVERS)
def test_a_cover_with_a_picture_shows_it(tmp_path, cover):
    design = dict(BASE, composition={"cover": cover}, cover={"image": _picture_file(tmp_path)})
    _b, prs = _build(tmp_path, design, [POINTS], f"{cover}.pptx")
    pics = [s for s in prs.slides[0].shapes if s.shape_type == 13]
    assert len(pics) == 1 and pics[0].height >= Inches(7.4)       # the height of the page
    assert prs.slides[0].shapes.title.text_frame.text == "房地產市場趨勢與策略"


def test_a_picture_fills_its_box_without_being_stretched(tmp_path):
    design = dict(BASE, composition={"cover": "full"}, cover={"image": _picture_file(tmp_path, size=(800, 800))})
    _b, prs = _build(tmp_path, design, [POINTS])
    pic = [s for s in prs.slides[0].shapes if s.shape_type == 13][0]
    assert pic.width >= W - Inches(0.05) and pic.crop_top > 0.2 and abs(pic.crop_top - pic.crop_bottom) < 0.01


def test_a_picture_slide_gives_the_picture_half_the_page(tmp_path):
    spec = {"title": "楊梅生活圈", "layout": "picture", "image": _picture_file(tmp_path),
            "bullets": ["五楊高架十分鐘上國道", "幼獅工業區就業人口", "學區與市場走路可到"]}
    built, prs = _build(tmp_path, BASE, [spec])
    assert built["layouts"] == ["picture"] and built["slides_that_show"] == 1
    pic = [s for s in prs.slides[1].shapes if s.shape_type == 13][0]
    assert Inches(5.5) < pic.width < Inches(6.3) and pic.height >= Inches(4.5)
    words = [s for s in prs.slides[1].shapes if s.has_text_frame and "五楊" in s.text_frame.text][0]
    assert words.left >= pic.left + pic.width or words.left + words.width <= pic.left
    built, _prs = _build(tmp_path, BASE, [dict(spec, image="")], "n.pptx")
    assert built["layouts"] != ["picture"]                 # no picture to show: the points decide


def test_a_chapter_page_with_a_picture_stands_on_it(tmp_path):
    spec = {"title": "市場現況", "layout": "section", "image": _picture_file(tmp_path)}
    _b, prs = _build(tmp_path, BASE, [spec])
    pic = [s for s in prs.slides[1].shapes if s.shape_type == 13][0]
    assert pic.width >= W - Inches(0.05) and "01" in _texts(prs.slides[1])


def _drawing(monkeypatch, tmp_path, fail=False):
    asked = []

    def generate(prompt, aspect, free):
        asked.append((prompt, aspect, free))
        if fail:
            return {"ok": False, "error": "429 quota exceeded"}
        out = io.BytesIO()
        Image.new("RGB", (640, 360), (200, 120, 60)).save(out, "PNG")
        return {"ok": True, "png": out.getvalue()}

    monkeypatch.setattr(deck_pictures, "_generate", generate)
    monkeypatch.setattr(deck_pictures, "_folder", lambda: Path(tmp_path) / "pics")
    return asked


def test_pictures_are_drawn_from_what_the_model_wrote_and_put_in_the_deck(tmp_path, monkeypatch):
    asked = _drawing(monkeypatch, tmp_path)
    design = dict(BASE, picture_style="扁平向量插畫", cover={"picture": "清晨的城市天際線"})
    slides = [{"title": "楊梅", "layout": "picture", "picture": "小鎮車站前的街景", "bullets": ["一", "二"]},
              {"title": "流程", "layout": "steps", "bullets": ["現勘：調查", "定價：比對", "成交：履保"]}]
    out = _run(tmp_path, monkeypatch, slides, design)
    assert out.success and "畫了 2 張插圖" in out.summary
    assert len(asked) == 2 and all("扁平向量插畫" in p and "不要有任何文字" in p for p, _a, _f in asked)
    assert sorted(free for _p, _a, free in asked) == [False, True]     # only the first may use the free service
    prs = Presentation(str(Path(tmp_path) / "t.pptx"))
    assert [s for s in prs.slides[0].shapes if s.shape_type == 13]
    assert [s for s in prs.slides[1].shapes if s.shape_type == 13]
    again = _run(tmp_path, monkeypatch, slides, design)             # the same words: nothing drawn twice
    assert again.success and len(asked) == 2


def test_the_cover_and_chapter_pages_get_a_picture_the_model_did_not_write():
    slides = [{"title": "市場現況", "layout": "section"}, POINTS, {"title": "策略", "layout": "section"},
              {"title": "結語", "layout": "section"}, {"title": "第四章", "layout": "section"}]
    jobs = deck_pictures.wanted(dict(BASE, concept="沉穩的研究報告"), slides, False, "房地產市場趨勢")
    assert [j["at"] for j in jobs] == ["cover", 0, 2]               # the cover and two chapters, no more
    assert "房地產市場趨勢" in jobs[0]["prompt"] and "沉穩的研究報告" in jobs[0]["prompt"]
    assert "市場現況" in jobs[1]["prompt"]
    assert deck_pictures.wanted(dict(BASE, pictures="none"), slides, False, "x") == []
    assert deck_pictures.wanted(dict(BASE, cover={"picture": "none"}), [POINTS], False, "x") == []
    many = [dict(POINTS, layout="picture", picture=f"圖 {i}") for i in range(8)]
    assert len(deck_pictures.wanted(dict(BASE, cover={"picture": "海"}), many, False, "x")) == deck_pictures.MAX_PICTURES


def test_pictures_that_cannot_be_drawn_are_said_and_the_deck_is_still_made(tmp_path, monkeypatch):
    _drawing(monkeypatch, tmp_path, fail=True)
    out = _run(tmp_path, monkeypatch, [POINTS], dict(BASE, cover={"picture": "清晨的城市"}))
    assert out.success and "沒畫出來" in out.summary and "不能畫圖" in out.summary
    assert not [s for s in Presentation(str(Path(tmp_path) / "t.pptx")).slides[0].shapes if s.shape_type == 13]


def test_a_unit_test_never_asks_the_image_model(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, [POINTS], dict(BASE, cover={"picture": "清晨的城市"}))
    assert out.success and "沒畫出來" in out.summary                # (the stand-in in conftest answered)


# ── a deck that is open, a logo's cover, and the two routes that took the sentence ──

def test_a_deck_that_is_open_is_not_written_over(tmp_path, monkeypatch):
    """Installed log, 2026-11-15 14:02: 「產生 PowerPoint 失敗：PermissionError」 - the deck to
    be replaced was open in the owner's office program."""
    design = dict(BASE, pictures="none")
    first = _run(tmp_path, monkeypatch, [POINTS], design)
    real = office.os.replace

    def replace(src, dst):
        if str(dst) == first.data["local_path"]:
            raise PermissionError("open elsewhere")
        return real(src, dst)

    monkeypatch.setattr(office.os, "replace", replace)
    again = _run(tmp_path, monkeypatch, [POINTS, POINTS], design)
    assert again.success and again.data["local_path"] != first.data["local_path"]
    assert "正開著" in again.summary and Path(again.data["local_path"]).is_file()
    assert not list(Path(tmp_path).glob("*making*"))


def test_a_logo_decides_the_covers_colours_too(tmp_path):
    design = {"logo": _logo(tmp_path), "cover": {"background": "#F5A623", "title_color": "#000000"},
              "colors": {"primary": "#F5A623", "outer": "#F5A623"}}
    look = slide_look.parse(design, "某公司簡報")
    assert look.cover_bg != (0xF5, 0xA6, 0x23) and look.outer != (0xF5, 0xA6, 0x23)


@pytest.mark.parametrize("said,making", [
    ("我的PPT內容，內容是關於現在的，房地產趨勢，用範例房屋風格來做，存到 D:/x，檔名 趨勢.pptx", True),
    ("這份簡報幫我重新設計", True),
    ("幫我建立一個叫簡報的資料夾", False),
    ("把簡報資料夾打開", False)])
def test_the_thing_first_and_the_making_after_it_is_still_making(said, making):
    from app.agent import loop

    assert bool(loop._MAKES_SOMETHING_RE.search(said)) is making


def test_a_path_to_save_to_is_not_a_file_to_read():
    from app.agent.skills import read_document

    assert not read_document._eligible("我的PPT內容是關於房地產趨勢，用範例房屋風格來做，存到 C:/Users/me/Downloads/趨勢.pptx")
    assert not read_document._eligible("幫我做一份簡報，內容是年度回顧，檔名 C:/Users/me/Desktop/回顧.pptx")
    assert read_document._eligible("幫我讀 C:/nope/不存在的報表.xlsx")
    assert read_document._eligible("打開 C:/Users/me/Desktop/回顧.pptx 看一下內容")
