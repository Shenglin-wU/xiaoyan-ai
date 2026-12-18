"""Owner, 2026-11-10: 「他是否可以做ppt 做的ppt是否專業美觀?」

The deck made for 「把實價登錄做成PPT」 was read slide by slide: three points at 18 pt
left two thirds of a slide empty, a card 4.3 inches tall held one small line, and four
deals were four long bullets nobody could compare."""

from __future__ import annotations

from pptx import Presentation
from pptx.util import Pt

from app.tools import slide_design


def _build(tmp_path, slides):
    path = tmp_path / "deck.pptx"
    built = slide_design.build("標題", "", slides, path)
    return built, Presentation(str(path))


def _sizes(slide):
    return [run.font.size for shape in slide.shapes if shape.has_text_frame and shape != slide.shapes.title
            for p in shape.text_frame.paragraphs for run in p.runs if run.font.size]


def test_few_points_are_large_and_many_are_smaller(tmp_path):
    _built, prs = _build(tmp_path, [
        {"title": "三點", "layout": "bullets", "bullets": ["第一點", "第二點", "第三點"]},
        {"title": "七點", "layout": "bullets", "bullets": [f"第{i}點" for i in range(7)]}])
    few, many = max(_sizes(prs.slides[1])), max(_sizes(prs.slides[2]))
    assert few >= Pt(26) and many <= Pt(20) and few > many


def test_a_label_is_set_apart_from_what_it_labels(tmp_path):
    _built, prs = _build(tmp_path, [{"title": "t", "layout": "bullets",
                                     "bullets": ["主力坪數：28～49 坪", "屋齡：約 2 年", "型態：電梯大樓", "車位：有"]}])
    runs = [(run.text, run.font.bold) for shape in prs.slides[1].shapes if shape.has_text_frame
            for p in shape.text_frame.paragraphs for run in p.runs]
    # The label stands in a column of its own (a box of its own, bold); what it labels
    # lines up beside it. Run together, a wrapped text came back under its label.
    assert ("主力坪數", True) in runs and ("28～49 坪", False) in runs


def test_a_card_shows_its_value_large(tmp_path):
    _built, prs = _build(tmp_path, [{"title": "t", "layout": "cards",
                                     "bullets": ["成交單價區間：28～40 萬/坪", "主力社區：鼎藏學苑"]}])
    by_text = {run.text: run.font.size for shape in prs.slides[1].shapes if shape.has_text_frame
               for p in shape.text_frame.paragraphs for run in p.runs}
    assert by_text["28～40 萬/坪"] >= Pt(24) and by_text["成交單價區間"] <= Pt(18)


def test_rows_of_one_shape_become_a_table(tmp_path):
    built, prs = _build(tmp_path, [{"title": "明細", "layout": "bullets", "bullets": [
        "8月 9樓：總價 899 萬｜單價 39.7 萬/坪", "8月 8樓：總價 700 萬｜單價 28.8 萬/坪",
        "7月 11樓：總價 1,520 萬｜單價 34.0 萬/坪"]}])
    assert built["layouts"] == ["table"]
    table = next(shape.table for shape in prs.slides[1].shapes if shape.has_table)
    assert len(table.rows) == 3 and len(table.columns) == 3
    assert table.cell(2, 1).text_frame.text == "總價 1,520 萬"


def test_a_table_given_as_a_table_keeps_its_header_and_continues_when_long(tmp_path):
    rows = [[f"115/{m:02d}", f"{m} 樓", f"{700 + m} 萬"] for m in range(1, 12)]
    built, prs = _build(tmp_path, [{"title": "成交", "layout": "table",
                                    "table": {"columns": ["月份", "樓層", "總價"], "rows": rows}}])
    assert built["layouts"] == ["table", "table"] and built["continued"]
    first = next(shape.table for shape in prs.slides[1].shapes if shape.has_table)
    second = next(shape.table for shape in prs.slides[2].shapes if shape.has_table)
    assert first.cell(0, 0).text_frame.text == "月份" and second.cell(0, 2).text_frame.text == "總價"
    assert len(first.rows) == slide_design.MAX_TABLE_ROWS + 1 and len(second.rows) == 3 + 1


def test_points_that_are_not_rows_stay_a_list(tmp_path):
    built, _prs = _build(tmp_path, [{"title": "t", "layout": "bullets", "bullets": [
        "先看地段與生活機能，再比同社區的成交行情，最後才確認屋況", "議價前先問清楚屋主的售屋動機",
        "貸款成數：先問兩家銀行", "簽約前把口頭承諾寫進合約", "交屋當天逐項驗收"]}])
    assert built["layouts"] == ["bullets"]
