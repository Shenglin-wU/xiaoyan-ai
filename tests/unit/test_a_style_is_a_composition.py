"""Owner, 2026-11-15, on a 22-slide deck 小言 made 「in a company's style」: 「太醜了也不專業
也不是範例房屋風格」, 「人是看圖片比較多的…都是文字大家都會想睡覺」, 「我需要他能有各種風格 不是卡在一種
版本內換顏色就是風格」, 「不要鎖死範例房屋的 要看別的使用者想用哪種風格」, 「我不要模板套進去 我要他自己
思考…無數種」.

* Every deck had one skeleton (title along the top, content under it) in different colours.
  The design now also says how the pages are COMPOSED, each part decided on its own.
* 「某品牌的風格」 was a guess at its colours. A brand's colours are read off its logo.
* The deck had no chart, steps or comparison; the tool now counts what shows something.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.util import Inches

from app.tools import office, slide_design, slide_look

W = Inches(13.333)
POINTS = {"title": "買方在意什麼", "layout": "cards",
          "bullets": ["總價：先看負擔得起的月付金，再回頭挑坪數與屋齡", "地段：通勤三十分鐘內、生活機能走路可到",
                      "屋況：不想再花大錢整理，寧可買新一點"]}
# (An empty list of decorations: these tests count the shapes a layout draws, so the
# background art the engine makes for a bare design is left out on purpose.)
BASE = {"colors": {"background": "#FFFFFF", "primary": "#12284C", "accent": "#F08A24"}, "decorations": []}


def _build(tmp_path, design, slides, name="d.pptx", title="房地產市場趨勢與策略"):
    path = tmp_path / name
    built = slide_design.build(title, "2026 年度分析", slides, path, design=design)
    return built, Presentation(str(path))


def _shapes(slide):
    return [(s.left, s.top, s.width, s.height) for s in slide.shapes]


def _texts(slide) -> list:
    return [s.text_frame.text for s in slide.shapes if s.has_text_frame and s.text_frame.text]


def _logo(tmp_path, colour=(200, 49, 66), ink=(50, 50, 50)) -> str:
    """A mark in the brand's colour beside dark lettering, with soft edges between them."""
    img = Image.new("RGBA", (900, 220), (255, 255, 255, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((10, 10, 210, 210), fill=colour + (255,))
    d.ellipse((60, 60, 160, 160), fill=(255, 255, 255, 255))
    for i in range(5):
        d.rectangle((260 + i * 125, 40, 360 + i * 125, 180), fill=ink + (255,))
    path = tmp_path / "logo.png"
    img.resize((450, 110), Image.LANCZOS).resize((900, 220), Image.LANCZOS).save(path)
    return str(path)


# ── a composition is a skeleton ──────────────────────────────────────────────

def test_the_same_slides_in_two_compositions_are_two_skeletons(tmp_path):
    _b, top = _build(tmp_path, dict(BASE, composition={"page": "plain"}), [POINTS], "a.pptx")
    _b, side = _build(tmp_path, dict(BASE, composition={"page": "side"}), [POINTS], "b.pptx")
    a, b = top.slides[1], side.slides[1]
    assert a.shapes.title.width > Inches(8) and a.shapes.title.top < Inches(1)
    # the title stands in a panel down one side, and nothing of the content is under it
    assert b.shapes.title.width < Inches(4.2) and b.shapes.title.left < Inches(1)
    panel = max((s for s in b.shapes if s.height >= Inches(7.4) and s.width < Inches(6)), key=lambda s: s.width)
    body = [s for s in b.shapes if s.has_text_frame and "月付金" in s.text_frame.text][0]
    assert body.left >= panel.left + panel.width
    assert _shapes(a) != _shapes(b)


@pytest.mark.parametrize("page", slide_look.PAGES)
def test_every_architecture_keeps_the_content_on_the_page(tmp_path, page):
    slides = [POINTS,
              {"title": "三個數字", "layout": "stats", "bullets": ["成交量年減：-25%（多數都會區下滑）", "去化：75 天",
                                                              "首購：46%", "議價率：8%"]},
              {"title": "流程", "layout": "steps", "bullets": ["現勘：調查", "定價：比對", "曝光：平台", "成交：履保"]},
              {"title": "對照", "layout": "compare", "left": {"title": "自己賣", "bullets": ["省仲介費", "自己帶看"]},
               "right": {"title": "委託", "bullets": ["買方名單", "履約保證"]}},
              {"title": "行情", "layout": "table", "table": {"columns": ["區", "單價"], "rows": [["楊梅", "32"], ["中壢", "41"]]}},
              {"title": "聯絡", "layout": "contact", "bullets": ["姓名：王先生", "電話：0912-345-678"]}]
    built, prs = _build(tmp_path, dict(BASE, composition={"page": page, "footer": "line"}), slides, f"{page}.pptx")
    assert built["design"]["page"] == page
    for slide in list(prs.slides)[1:]:
        for s in slide.shapes:
            if s.rotation:                       # a rail's name is turned on its side
                continue
            assert s.left >= -Inches(0.05) and s.left + s.width <= W + Inches(0.05), (page, s.name)
            assert s.top >= -Inches(0.05) and s.top + s.height <= Inches(7.55), (page, s.name)


def test_paper_lies_on_an_outer_colour(tmp_path):
    design = dict(BASE, composition={"page": "paper"})
    design["colors"] = dict(BASE["colors"], background="#F7F2E8", outer="#2B2B2B")
    _b, prs = _build(tmp_path, design, [POINTS])
    slide = prs.slides[1]
    assert str(slide.background.fill.fore_color.rgb) == "2B2B2B"
    sheet = max((s for s in slide.shapes if s.shape_type == 1), key=lambda s: s.width * s.height)
    assert str(sheet.fill.fore_color.rgb) == "F7F2E8" and sheet.width < W and sheet.left > 0


def test_a_panel_stands_on_the_side_and_at_the_width_that_was_written(tmp_path):
    design = dict(BASE, composition={"page": "side", "side": "right", "panel_width": 36})
    _b, prs = _build(tmp_path, design, [POINTS])
    slide = prs.slides[1]
    panel = [s for s in slide.shapes if s.height >= Inches(7.4) and Inches(4.5) < s.width < Inches(5.1)][0]
    assert panel.left + panel.width >= W - Inches(0.02) and slide.shapes.title.left > Inches(8)


@pytest.mark.parametrize("cover", slide_look.COVERS)
def test_every_cover_is_composed_its_own_way(tmp_path, cover):
    built, prs = _build(tmp_path, dict(BASE, composition={"cover": cover}), [POINTS], f"{cover}.pptx")
    assert built["design"]["cover"] == cover
    title = prs.slides[0].shapes.title
    assert title.text_frame.text == "房地產市場趨勢與策略" and 0 <= title.left and title.left + title.width <= W
    seen = getattr(test_every_cover_is_composed_its_own_way, "seen", set())
    key = (title.left, title.top, title.width, len(prs.slides[0].shapes))
    assert key not in seen
    seen.add(key)
    test_every_cover_is_composed_its_own_way.seen = seen


def test_chapter_pages_count_themselves(tmp_path):
    slides = [{"title": "市場", "layout": "section"}, POINTS, {"title": "策略", "layout": "section"}]
    for kind in ("number", "watermark"):
        _b, prs = _build(tmp_path, dict(BASE, composition={"section": kind}), slides, f"{kind}.pptx")
        assert "01" in _texts(prs.slides[1]) and "02" in _texts(prs.slides[3])


def test_cards_run_the_way_the_design_says_and_one_is_the_one_to_remember(tmp_path):
    spec = dict(POINTS, highlight=2)
    _b, cols = _build(tmp_path, dict(BASE, composition={"cards": "columns"}), [spec], "c.pptx")
    _b, rows = _build(tmp_path, dict(BASE, composition={"cards": "rows"}), [spec], "r.pptx")

    def heads(prs):
        return [s for s in prs.slides[1].shapes if s.has_text_frame and s.text_frame.text in ("總價", "地段", "屋況")]

    assert len({s.top for s in heads(cols)}) == 1 and len({s.left for s in heads(cols)}) == 3
    assert len({s.top for s in heads(rows)}) == 3 and len({s.left for s in heads(rows)}) == 1
    filled = [str(s.fill.fore_color.rgb) for s in cols.slides[1].shapes
              if s.shape_type == 1 and s.fill.type == 1 and s.height > Inches(1.2)]
    assert filled.count("12284C") == 1                     # only the second card takes the deck's colour


def test_open_cards_have_no_boxes(tmp_path):
    design = dict(BASE, shape={"style": "open"})
    _b, prs = _build(tmp_path, design, [POINTS])
    assert not [s for s in prs.slides[1].shapes if s.shape_type == 1 and s.height > Inches(1.2) and s.width > Inches(1)]
    assert {"01", "02", "03"} <= set(_texts(prs.slides[1]))


def test_what_is_not_written_is_still_composed_and_two_decks_differ():
    looks = [slide_look.parse(None, f"第 {i} 份簡報") for i in range(40)]
    assert len({(k.page, k.cover_layout, k.section_layout, k.card_flow, k.card_style) for k in looks}) >= 12
    assert slide_look.parse(None, "同一份") .page == slide_look.parse(None, "同一份").page


def test_a_word_that_is_no_composition_is_not_one():
    look = slide_look.parse(dict(BASE, composition={"page": "hexagon", "cover": "??", "panel_width": 900}), "x")
    assert look.page == "plain" and look.cover_layout in slide_look.COVERS and look.panel_width == 40


# ── a brand's style is its logo ──────────────────────────────────────────────

def test_a_brands_colour_is_the_vivid_one_in_its_logo(tmp_path):
    found = slide_look.colours_of_logo(_logo(tmp_path))
    r, g, b = found["primary"]
    assert r > 180 and g < 80 and b < 95                   # the red, not a blend of it with the lettering
    assert max(found["ink"]) < 80


@pytest.mark.parametrize("colour", [(0, 110, 200), (20, 150, 90), (240, 130, 20)])
def test_any_brand_is_read_the_same_way(tmp_path, colour):
    look = slide_look.parse({"logo": _logo(tmp_path, colour)}, "某公司簡報")
    assert look.from_logo and all(abs(a - b) <= 20 for a, b in zip(look.primary, colour))
    assert not slide_look.is_dark(look.bg)


def test_the_logo_is_on_the_cover_and_in_the_corner(tmp_path):
    built, prs = _build(tmp_path, {"logo": _logo(tmp_path)}, [POINTS])
    assert "取自 logo" in built["design"]["summary"]
    cover = [s for s in prs.slides[0].shapes if s.shape_type == 13]
    corner = [s for s in prs.slides[1].shapes if s.shape_type == 13]
    assert len(cover) == 1 and len(corner) == 1
    assert corner[0].height < Inches(0.6) and corner[0].left > Inches(9) and corner[0].top < Inches(1.2)
    assert prs.slides[0].shapes.title.left > Inches(4)      # the words are on the light side of the cover


def test_a_logo_that_is_not_there_changes_nothing(tmp_path):
    look = slide_look.parse({"logo": str(tmp_path / "nothing.png")}, "某公司簡報")
    assert not look.logo and not look.from_logo


# ── showing instead of telling ───────────────────────────────────────────────

def test_a_figure_stands_apart_from_what_is_said_about_it(tmp_path):
    _b, prs = _build(tmp_path, BASE, [{"title": "數字", "layout": "stats",
                                       "bullets": ["成交量年減：-25%（多數都會區成交量明顯下滑）", "首購占比：46%"]}])
    texts = _texts(prs.slides[1])
    assert "−25%" in texts and "多數都會區成交量明顯下滑" in texts and "46%" in texts


def test_points_with_no_number_are_not_drawn_as_figures(tmp_path):
    built, _prs = _build(tmp_path, BASE, [{"title": "建議", "bullets": ["開價：貼近實價登錄", "屋況：先處理漏水",
                                                                    "時機：年後是高峰"]}])
    assert built["layouts"] == ["cards"]
    built, _prs = _build(tmp_path, BASE, [{"title": "數字", "bullets": ["成交：38 筆", "去化：47 天"]}])
    assert built["layouts"] == ["stats"]


def test_steps_and_a_comparison_are_drawn(tmp_path):
    built, prs = _build(tmp_path, BASE, [
        {"title": "流程", "layout": "steps", "bullets": ["現勘：調查", "定價：比對", "成交：履保"]},
        {"title": "對照", "layout": "compare", "left": {"title": "自己賣", "bullets": ["省仲介費"]},
         "right": {"title": "委託", "bullets": ["履約保證"]}}])
    assert built["layouts"] == ["steps", "compare"] and built["slides_that_show"] == 2
    ovals = [s for s in prs.slides[1].shapes if s.shape_type == 1 and s.width == s.height and s.width > Inches(0.5)]
    assert len(ovals) == 3
    assert {"自己賣", "委託", "省仲介費", "履約保證"} <= set(_texts(prs.slides[2]))


def test_a_comparison_with_one_side_empty_is_not_one(tmp_path):
    built, _prs = _build(tmp_path, BASE, [{"title": "對照", "layout": "compare", "bullets": ["甲", "乙"],
                                           "left": {"title": "自己賣", "bullets": ["省仲介費"]}}])
    assert built["layouts"] != ["compare"]


def test_where_a_figure_comes_from_is_on_its_slide(tmp_path):
    _b, prs = _build(tmp_path, BASE, [{"title": "成交量", "layout": "chart", "source": "內政部不動產資訊平台",
                                       "chart": {"type": "line", "categories": ["2024", "2025"],
                                                 "series": [{"name": "棟數", "values": [35, 28]}]}}])
    assert "資料來源：內政部不動產資訊平台" in _texts(prs.slides[1])


def test_a_pie_names_its_slices(tmp_path):
    _b, prs = _build(tmp_path, BASE, [{"title": "組成", "layout": "chart",
                                       "chart": {"type": "pie", "categories": ["首購", "換屋"],
                                                 "series": [{"name": "占比", "values": [60, 40]}]}}])
    chart = [s for s in prs.slides[1].shapes if s.has_chart][0].chart
    labels = chart.plots[0].data_labels
    assert labels.show_category_name and labels.show_percentage and not chart.has_legend


def test_contact_lines_fit(tmp_path):
    _b, prs = _build(tmp_path, dict(BASE, composition={"page": "side"}),
                     [{"title": "聯絡", "layout": "contact",
                       "bullets": ["姓名：王先生", "電話：0912-345-678", "LINE：@home888",
                                   "地址：桃園市楊梅區某某路一段 100 號"]}])
    boxes = sorted((s for s in prs.slides[1].shapes if s.has_text_frame
                    and s.text_frame.text[:2] in ("姓名", "電話", "LI", "地址")), key=lambda s: s.top)
    assert len(boxes) == 4
    for upper, lower in zip(boxes, boxes[1:]):
        assert upper.top + upper.height <= lower.top + 1


def test_no_smeared_bold_in_a_typeface_with_no_bold_cut(tmp_path):
    design = dict(BASE, fonts={"title": "明體", "body": "細黑"})
    _b, prs = _build(tmp_path, design, [POINTS])
    for s in prs.slides[1].shapes:
        if not s.has_text_frame:
            continue
        for p in s.text_frame.paragraphs:
            for run in p.runs:
                assert not (run.font.bold and run.font.name in ("PMingLiU", "Microsoft JhengHei Light")), run.text


# ── what the tool says to the model ──────────────────────────────────────────

def _run(tmp_path, monkeypatch, slides, design=None):
    monkeypatch.setattr(office, "_office_target", lambda payload, title, ext: Path(tmp_path) / "t.pptx")
    return office._create_presentation({"title": "市場分析", "slides": slides, "design": design})


def test_a_deck_of_text_is_told_to_show_something(tmp_path, monkeypatch):
    slides = [{"title": f"第 {i} 點", "layout": "bullets", "bullets": ["一句說明", "再一句說明", "第三句說明", "第四句",
                                                                    "第五句說明文字"]} for i in range(6)]
    out = _run(tmp_path, monkeypatch, slides, BASE)
    # Not kept the first time: sent back with what to do, and nothing is saved.
    assert not out.success and out.error_type == "deck_needs_more_to_look_at"
    assert "只有 0 張" in out.error_message and "web_search" in out.error_message and "picture" in out.error_message
    assert not (Path(tmp_path) / "t.pptx").exists() and not list(Path(tmp_path).glob("*making*"))
    # Made again the same way it is kept (a subject with nothing to chart still gets its
    # deck), and the model is still told.
    again = _run(tmp_path, monkeypatch, slides, BASE)
    assert again.success and "只有 0 張" in again.summary and "不可編造" in again.summary


def test_a_deck_about_how_things_are_going_with_no_chart_is_sent_back(tmp_path, monkeypatch):
    slides = [{"title": "三個數字", "layout": "stats", "source": "自有", "bullets": ["成交：38 筆", "去化：47 天"]},
              {"title": "流程", "layout": "steps", "bullets": ["現勘：調查", "定價：比對", "成交：履保"]},
              {"title": "對照", "layout": "compare", "left": {"title": "甲", "bullets": ["一"]},
               "right": {"title": "乙", "bullets": ["二"]}},
              POINTS, dict(POINTS, title="另一頁"), dict(POINTS, title="第三頁")]
    monkeypatch.setattr(office, "_office_target", lambda payload, title, ext: Path(tmp_path) / "t.pptx")
    out = office._create_presentation({"title": "房地產市場趨勢", "slides": slides, "design": BASE})
    assert not out.success and "沒有任何一張圖表" in out.error_message
    office._DECK_SENT_BACK.clear()
    kept = office._create_presentation({"title": "社區中秋晚會流程", "slides": slides, "design": BASE})
    assert kept.success                                    # nothing about it calls for a chart


def test_a_short_deck_is_never_sent_back(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, [POINTS, dict(POINTS, title="二"), dict(POINTS, title="三")], BASE)
    assert out.success


def test_a_deck_that_shows_is_not_nagged(tmp_path, monkeypatch):
    slides = [{"title": "數字", "layout": "stats", "bullets": ["成交：38 筆", "去化：47 天"]},
              {"title": "流程", "layout": "steps", "bullets": ["現勘：調查", "定價：比對", "成交：履保"]},
              POINTS, {"title": "說明", "bullets": ["一句說明", "再一句說明文字比較長一點點", "第三句說明", "四", "五"]},
              {"title": "對照", "layout": "compare", "left": {"title": "甲", "bullets": ["一"]},
               "right": {"title": "乙", "bullets": ["二"]}}]
    out = _run(tmp_path, monkeypatch, slides, BASE)
    assert out.success and "看的人會累" not in out.summary


def test_the_schema_lets_the_model_compose_and_names_no_brand():
    design = office._PRESENTATION_SCHEMA["properties"]["design"]
    comp = design["properties"]["composition"]["properties"]
    assert set(comp["page"]["enum"]) == set(slide_look.PAGES)
    assert set(comp["cover"]["enum"]) == set(slide_look.COVERS)
    assert set(comp["section"]["enum"]) == set(slide_look.SECTIONS)
    assert "logo" in design["properties"]
    layouts = office._PRESENTATION_SCHEMA["properties"]["slides"]["items"]["properties"]["layout"]["enum"]
    assert set(layouts) == set(slide_design.LAYOUTS)
    import json

    text = json.dumps(office._PRESENTATION_SCHEMA, ensure_ascii=False)
    assert "範例房屋" not in text and "模板" in design["description"] and "不可編造" in text


# ── thought through each time ────────────────────────────────────────────────

def test_figures_with_no_source_are_marked_on_their_slide_and_said(tmp_path, monkeypatch):
    slides = [{"title": "三個數字", "layout": "stats", "bullets": ["自住占比：78%", "議價空間：8.5%", "成交天數：48 天"]},
              {"title": "有出處", "layout": "stats", "source": "內政部", "bullets": ["棟數：26.9 萬", "年減：5%"]}]
    from app.agent import cancellation, turn_context

    monkeypatch.setattr(cancellation, "active", lambda: "deck-conv")
    monkeypatch.setattr(turn_context, "_FOUND", {})
    turn_context.note_found("deck-conv")                  # something was really looked up
    out = _run(tmp_path, monkeypatch, slides, BASE)
    assert "「三個數字」" in out.summary and "示意" in out.summary and "「有出處」" not in out.summary
    prs = Presentation(str(Path(tmp_path) / "t.pptx"))
    assert slide_design.UNSOURCED in _texts(prs.slides[1])
    assert slide_design.UNSOURCED not in _texts(prs.slides[2]) and "資料來源：內政部" in _texts(prs.slides[2])


def test_a_source_written_down_with_nothing_looked_up_is_not_a_source(tmp_path, monkeypatch):
    """Live, 2026-11-15: a chart of six cities' prices came with 「資料來源：實價登錄」 and no
    lookup anywhere in the turn."""
    from app.agent import cancellation, turn_context

    monkeypatch.setattr(cancellation, "active", lambda: "deck-conv")
    monkeypatch.setattr(turn_context, "_FOUND", {})
    turn_context.set_owner_text("幫我做一份房市簡報")
    slides = [{"title": "各都單價", "layout": "chart", "source": "實價登錄",
               "chart": {"type": "column", "categories": ["台北", "新北"], "series": [{"name": "單價", "values": [78, 45]}]}}]
    out = _run(tmp_path, monkeypatch, slides, BASE)
    prs = Presentation(str(Path(tmp_path) / "t.pptx"))
    assert slide_design.UNSOURCED in _texts(prs.slides[1]) and "資料來源：實價登錄" not in _texts(prs.slides[1])
    assert "「各都單價」" in out.summary and "自己寫上出處不算" in out.summary


def test_the_owners_own_numbers_are_theirs(tmp_path, monkeypatch):
    from app.agent import cancellation, turn_context

    monkeypatch.setattr(cancellation, "active", lambda: "deck-conv")
    monkeypatch.setattr(turn_context, "_FOUND", {})
    turn_context.set_owner_text("幫我做簡報：今年成交 38 筆、平均去化 47 天、總額 6.2 億")
    slides = [{"title": "今年成績", "layout": "stats", "source": "自有資料",
               "bullets": ["成交：38 筆", "去化：47 天", "總額：6.2 億"]}]
    out = _run(tmp_path, monkeypatch, slides, BASE)
    prs = Presentation(str(Path(tmp_path) / "t.pptx"))
    assert slide_design.UNSOURCED not in _texts(prs.slides[1]) and "示意" not in out.summary
    turn_context.set_owner_text("")


def test_the_last_decks_are_said_before_the_next_one(tmp_path, monkeypatch):
    from app.agent import loop
    from app.tools import deck_memory

    first = deck_memory.note()
    assert "web_search" in first and "file_search" in first and "picture" in first and "最近做過" not in first
    _run(tmp_path, monkeypatch, [POINTS], dict(BASE, composition={"page": "side", "cover": "band"}))
    said = deck_memory.note()
    assert "「市場分析」" in said and "標題在側欄" in said and "橫帶封面" in said and "#12284C" in said
    assert loop._deck_note([{"name": "create_presentation"}]) == said
    assert loop._deck_note([{"name": "web_search"}]) == ""
    # the owner's words ask for a deck and the tool can be asked for: said before the first step
    can_ask = [{"name": "create_presentation"}, {"name": "web_search"}]
    assert loop._deck_note([{"name": "web_search"}], "幫我做一份房市的PPT", can_ask) == said
    assert loop._deck_note([{"name": "web_search"}], "明天天氣如何", can_ask) == ""
    for i in range(9):
        deck_memory.remember(f"第 {i} 份", {"page": "plain", "cover": "full"}, ["cards"])
    assert len(deck_memory.recent()) == deck_memory.KEEP and "市場分析" not in deck_memory.note()


def test_colours_from_a_logo_are_said_as_the_logos(tmp_path, monkeypatch):
    design = {"logo": _logo(tmp_path), "concept": "品牌黃配深灰", "colors": {"primary": "#E8A020"}}
    out = _run(tmp_path, monkeypatch, [POINTS], design)
    assert "取自 logo" in out.summary and "品牌黃" not in out.summary


def test_wordy_cards_fill_their_share_of_the_page(tmp_path):
    spec = {"title": "四個因素", "layout": "cards",
            "bullets": ["政策面：央行房市管制與選擇性信用管制持續觀察政策成效", "利率面：利率維持在相對高檔，購屋族資金成本與每月還款負擔提高",
                        "供給面：前幾年預售完工交屋潮陸續到位，市場成屋賣壓漸顯", "剛需面：人口結構高齡化與少子化，單身與頂客族住宅需求攀升"]}
    _b, prs = _build(tmp_path, dict(BASE, composition={"page": "plain", "cards": "columns"}), [spec])
    cards = [s for s in prs.slides[1].shapes if s.shape_type == 1 and s.width > Inches(2) and s.height > Inches(1.5)]
    assert len(cards) == 4 and min(c.height for c in cards) >= Inches(2.7)


@pytest.mark.parametrize("said", [
    "幫我做一份國小自然課「水的三態」的教學簡報，風格要可愛",
    "幫我做一份數學課的簡報，風格活潑一點，放到 D:/下載/簡報風格實測",
    "設計一張科學園遊會的海報，風格要像這些貼文一樣熱鬧",
    "我們學校要做一份招生簡報，風格正式"])
def test_a_deck_asked_for_in_a_style_is_not_learning_a_writing_style(said):
    from app.agent import router_style

    assert not router_style._has_paste_style_cue(said)


@pytest.mark.parametrize("said", ["學我這些貼文的風格：", "幫我學習以下貼文的語氣", "請學一下我的寫法"])
def test_learning_a_writing_style_is_still_heard(said):
    from app.agent import router_style

    assert router_style._has_paste_style_cue(said)


def test_a_deck_made_again_takes_the_place_of_the_one_just_made(tmp_path, monkeypatch):
    made = []

    def target(payload, title, ext):
        made.append(Path(tmp_path) / f"deck_{len(made)}.pptx")
        return made[-1]

    monkeypatch.setattr(office, "_office_target", target)
    first = office._create_presentation({"title": "市場分析", "slides": [POINTS], "design": BASE})
    again = office._create_presentation({"title": "市場分析", "slides": [POINTS, POINTS], "design": BASE})
    assert first.data["local_path"] == again.data["local_path"] and len(made) == 1
    assert "取代剛剛那一份" in again.summary and len(Presentation(again.data["local_path"]).slides) == 3
    other = office._create_presentation({"title": "另一份", "slides": [POINTS], "design": BASE})
    assert other.data["local_path"] != first.data["local_path"] and "取代" not in other.summary
