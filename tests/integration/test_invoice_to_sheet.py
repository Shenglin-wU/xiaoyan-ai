"""invoice_to_sheet on real pictures: receipts carrying the two e-invoice QR codes are
read into an expense workbook (items across both codes, a Big5 receipt, a photo with no
code named), checked against winning numbers, added again without duplicates, and the
owner's own workbook is asked about before it is changed."""

from __future__ import annotations

import io

import openpyxl
import segno
from PIL import Image, ImageDraw

from app.agent import executor, invoice_lottery
from app.db import database
from app.tools import manifest

CHECK = "ABCDEFGHIJKLMNOPQRSTUVWX"


def _left(number: str, roc: str, total: int, seller: str, tail: bytes) -> bytes:
    head = f"{number}{roc}1234{total - 10:08X}{total:08X}00000000{seller}{CHECK}"
    return head.encode("ascii") + tail


def _receipt(path, left: bytes, right: bytes) -> None:
    canvas = Image.new("RGB", (900, 560), "white")
    ImageDraw.Draw(canvas).text((40, 20), "Electronic invoice", fill="black")
    for x, data in ((40, left), (470, right)):
        buf = io.BytesIO()
        segno.make(data, error="l", micro=False).save(buf, kind="png", scale=4, border=4)
        buf.seek(0)
        canvas.paste(Image.open(buf).convert("RGB"), (x, 80))
    canvas.save(path, quality=90)


def _rows(path):
    wb = openpyxl.load_workbook(path)
    return [list(r) for r in wb.active.iter_rows(values_only=True)]


def test_receipt_photos_become_an_expense_sheet(tmp_path, monkeypatch):
    database.add_workspace("invoice_ws", str(tmp_path), "output")
    monkeypatch.setattr(invoice_lottery, "fetch", lambda get=None: [
        {"period": "115年09-10月", "special": "99999999", "grand": "88888888",
         "first": ["11111678", "22222222", "33333333"], "claim": ""}])
    photos = tmp_path / "發票"
    photos.mkdir()
    _receipt(photos / "a.jpg",
             _left("AB12345678", "1150918", 145, "12345678",
                   ":**********:2:3:1:牛奶:1:65:吐司:2:40".encode("utf-8")),
             "**茶葉蛋:1:15".encode("utf-8"))
    _receipt(photos / "b.jpg",
             _left("CD87654321", "1150702", 60, "87654321", b":**********:1:1:0:" + "麵包".encode("big5") + b":1:60"),
             b"**")
    Image.new("RGB", (400, 300), "white").save(photos / "blank.jpg")

    r = executor.run_tool("invoice_to_sheet", {"photos_folder": str(photos), "save_to": str(tmp_path)},
                          confirmed=False)
    assert r.success and r.verified, r.error_message
    rows = _rows(r.data["local_path"])
    assert rows[0] == ["日期", "發票號碼", "賣方統編", "品項", "金額", "對獎", "照片"]
    by_number = {row[1]: row for row in rows[1:]}
    a = by_number["AB12345678"]
    assert a[2] == "12345678" and a[3] == "牛奶、吐司×2、茶葉蛋" and a[4] == 145
    assert a[5] == "中 六獎 200 元" and a[6] == "a.jpg"
    assert str(a[0])[:10] == "2026-09-18"
    b = by_number["CD87654321"]
    assert b[3] == "麵包" and b[5] == "還沒開獎或不在最近兩期"
    assert r.data["unreadable_photos"] == ["blank.jpg"] and "blank.jpg" in r.summary
    assert "合計 205 元" in r.summary and "中獎" in r.summary

    # The same photos again into the sheet 小言 just made: nothing doubled, no question.
    again = executor.run_tool("invoice_to_sheet", {"photos_folder": str(photos), "path": r.data["local_path"],
                                                   "check_lottery": False}, confirmed=False)
    assert again.success and again.data["added"] == 0 and len(_rows(r.data["local_path"])) == 3

    # The owner's own workbook is theirs: asked about first.
    own = tmp_path / "我的記帳.xlsx"
    wb = openpyxl.Workbook()
    wb.active.append(["日期", "發票號碼", "金額"])
    wb.save(own)
    asked = executor.run_tool("invoice_to_sheet", {"photos_folder": str(photos), "path": str(own)},
                              confirmed=False)
    assert asked.needs_confirmation

    # Said yes: the rows follow the owner's own columns, missing ones are added at the end.
    done = executor.run_tool("invoice_to_sheet", {"photos_folder": str(photos), "path": str(own),
                                                  "check_lottery": False}, confirmed=True)
    assert done.success and done.verified and done.data["added"] == 2
    rows = _rows(own)
    assert rows[0][:3] == ["日期", "發票號碼", "金額"] and "品項" in rows[0]
    by_number = {row[1]: row for row in rows[1:]}
    assert by_number["AB12345678"][2] == 145

    # A workbook with a chart in it is not rewritten (openpyxl would drop the chart).
    from openpyxl.chart import BarChart, Reference

    charted = tmp_path / "有圖表.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in (["日期", "發票號碼", "金額"], ["2026-01-01", "XX00000000", 10]):
        ws.append(r)
    chart = BarChart()
    chart.add_data(Reference(ws, min_col=3, min_row=1, max_row=2), titles_from_data=True)
    ws.add_chart(chart, "E2")
    wb.save(charted)
    kept = executor.run_tool("invoice_to_sheet", {"photos_folder": str(photos), "path": str(charted)},
                             confirmed=True)
    assert not kept.success and kept.error_type == "workbook_has_drawings" and "圖表" in kept.error_message
    edit = executor.run_tool("spreadsheet_edit", {"path": str(charted), "cells": [{"cell": "C2", "value": 20}]},
                             confirmed=True)
    assert not edit.success and edit.error_type == "workbook_has_drawings"

    manifest.record([{"tool_name": "invoice_to_sheet", "test_name": "test_receipt_photos_become_an_expense_sheet",
                      "passed": True}])
