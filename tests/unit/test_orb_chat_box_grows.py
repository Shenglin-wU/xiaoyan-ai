"""The chat box wraps and grows (owner, 2026-10-15).

A one-line Entry scrolled a long request out of sight: the owner saw only
「末聖誕派對的名單 需要人」 of 「幫我設個GOOGLE表單 我要收集社區想參加 2026歲末聖誕派對的名單…」.
"""

from __future__ import annotations

import tkinter as tk

import pytest

import app.orb.app as orb

LONG = ("幫我設個GOOGLE表單 我要收集社區想參加 2026歲末聖誕派對的名單 需要人可以 輸入社區名子、"
        "戶別、參加小朋友姓名、家長姓名、家長電話、備註等")


@pytest.fixture
def root():
    r = tk.Tk()
    r.withdraw()
    yield r
    r.destroy()


def test_it_speaks_the_entry_calls_the_panel_makes(root):
    box = orb._GrowingBox(root, font=("Microsoft JhengHei", 12))
    box.insert(0, "幫我查天氣")
    assert box.get() == "幫我查天氣", "no trailing newline from the Text widget"
    box.icursor("end")
    box.select_range(0, "end")
    assert box.selection_present()
    box.delete(0, "end")
    assert box.get() == ""


def test_a_long_request_grows_the_box_up_to_four_lines(root):
    seen = []
    box = orb._GrowingBox(root, on_lines=seen.append, width=24, font=("Microsoft JhengHei", 12))
    box.pack()
    root.update_idletasks()
    box.insert("end", LONG)
    root.update_idletasks()
    box._fit()
    assert seen and 2 <= seen[-1] <= orb._GrowingBox.MAX_LINES
    box.delete(0, "end")
    root.update_idletasks()
    box._fit()
    assert seen[-1] == 1, "sending empties the box back to one line"


def test_the_field_follows_the_box(root):
    class _Panel:
        _FIELD_LINE_PX = orb.ChatPanel._FIELD_LINE_PX
        _field_lines = orb.ChatPanel._field_lines
        _line_px = orb.ChatPanel._line_px
        _draw_field = orb.ChatPanel._draw_field
        _field_fill = "#fff"

    p = _Panel()
    p._field = tk.Canvas(root, height=40)
    p.entry = orb._GrowingBox(p._field)
    p.entry.place(x=12, y=8, height=24)
    p._field_lines(3)
    assert int(p._field.cget("height")) == 3 * p._line_px() + 4 + 16
    p._field_lines(1)
    assert int(p._field.cget("height")) == 40
