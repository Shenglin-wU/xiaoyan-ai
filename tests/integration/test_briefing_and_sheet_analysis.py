"""today_briefing and spreadsheet_analyze, driven through the executor.

The briefing reads the owner's real calendar and reminder stores (weather and news
are stubbed: the network is not what is being tested); the analysis reads a real
workbook, writes a real one with a native chart and a real PNG, and both are read
back from disk.
"""

from __future__ import annotations

import datetime as dt
import zipfile

import pytest

from app import paths
from app.agent import briefing, executor
from app.tools import manifest

openpyxl = pytest.importorskip("openpyxl")


def test_today_briefing_reads_the_owners_day():
    from app.routines import calendar_events as ce
    from app.routines import store

    store.clear_all()
    for e in ce._load():
        ce.remove(e["id"])
    # The briefing is read as of tomorrow morning: a 「today 23:00」 event cannot be
    # booked once the day is past it.
    morning = (dt.datetime.now(briefing._TAIPEI) + dt.timedelta(days=1)).replace(hour=7, minute=0, second=0,
                                                                                microsecond=0)
    today = morning.date()
    ce.add(title="牙醫回診", when=f"{today.isoformat()} 23:00")
    ce.add(title="繳房租", when=f"{(today + dt.timedelta(days=2)).isoformat()} 10:00")
    original = (briefing.weather_section, briefing.news_section, briefing._now)
    briefing._now = lambda: morning
    briefing.weather_section = lambda place: {"status": "ok", "location": place, "condition": "多雲",
                                              "temp_min": 20, "temp_max": 26, "rain_prob": 30}
    briefing.news_section = lambda: {"status": "unavailable", "reason": "offline"}
    try:
        r = executor.run_tool("today_briefing", {})
    finally:
        briefing.weather_section, briefing.news_section, briefing._now = original
    assert r.success and r.executed and r.verified
    assert "牙醫回診" in r.summary and "繳房租" in r.summary and "多雲" in r.summary
    assert "讀不到頭條" in r.summary                         # the missing section is said
    assert "news" in r.data["sections_missing"]
    briefing._now = lambda: morning
    try:
        only = executor.run_tool("today_briefing", {"sections": ["schedule"]})
    finally:
        briefing._now = original[2]
    assert only.success and "牙醫回診" in only.summary and "多雲" not in only.summary
    manifest.record([{"tool_name": "today_briefing", "test_name": "test_today_briefing_reads_the_owners_day",
                      "passed": True}])


def _ledger():
    folder = paths.UPLOADS_PATH / "sheet_test"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "家庭帳本.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "家庭帳本"
    ws.append(["日期", "分類", "金額"])
    for i, (d, cat, amt) in enumerate([
            (dt.date(2026, 7, 3), "餐飲", 320), (dt.date(2026, 7, 9), "交通", 1200),
            (dt.date(2026, 8, 1), "餐飲", "450 元"), (dt.date(2026, 8, 15), "房租", 15000),
            (dt.date(2026, 9, 2), "餐飲", 280), (dt.date(2026, 9, 20), "交通", "1,050")]):
        ws.append([d, cat, amt])
    wb.save(path)
    return path


def test_spreadsheet_analyze_groups_charts_and_keeps_the_original():
    source = _ledger()
    before = source.read_bytes()
    r = executor.run_tool("spreadsheet_analyze", {"path": str(source)})
    assert r.success and r.executed and r.verified, r.error_message
    assert "2026-07：1,520" in r.summary and "2026-08：15,450" in r.summary and "原本的檔案沒有動" in r.summary
    out = r.data["local_path"]
    wb = openpyxl.load_workbook(out)
    ws = wb["分析結果"]
    assert [c.value for c in ws[1]][:2] == ["每月（日期）", "金額（合計）"]
    assert ws["A2"].value == "2026-07" and ws["B2"].value == 1520
    assert "說明" in wb.sheetnames
    with zipfile.ZipFile(out) as z:
        assert any(n.startswith("xl/charts/chart") for n in z.namelist())
    png = r.data["extra_files"][0]["local_path"]
    from PIL import Image

    with Image.open(png) as im:
        assert im.size[0] > 800
    assert source.read_bytes() == before                      # the owner's file untouched

    pie = executor.run_tool("spreadsheet_analyze", {"path": str(source), "group_by": "分類", "chart": "pie"})
    assert pie.success and pie.data["chart"] == "pie" and "房租：15,000" in pie.summary

    missing = executor.run_tool("spreadsheet_analyze", {"path": str(source), "group_by": "不存在"})
    assert not missing.success and "找不到" in (missing.error_message or missing.summary)
    nofile = executor.run_tool("spreadsheet_analyze", {"path": str(source.with_name("沒有這個.xlsx"))})
    assert not nofile.success
    manifest.record([{"tool_name": "spreadsheet_analyze",
                      "test_name": "test_spreadsheet_analyze_groups_charts_and_keeps_the_original",
                      "passed": True}])
