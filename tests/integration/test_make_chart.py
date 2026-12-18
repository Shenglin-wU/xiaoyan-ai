"""make_chart draws a real picture from the numbers the owner gave.

「120、350、80 這三個數字幫我做成長條圖」 (2026-10-25) came back as a PowerPoint deck."""

from __future__ import annotations

import numpy as np
from PIL import Image

from app.agent import executor
from app.tools import manifest


def _run(args):
    return executor.run_tool("make_chart", args, confirmed=False)


def test_numbers_become_a_bar_line_and_pie_chart(tmp_path):
    bar = _run({"values": [120, 350, 80], "labels": ["一月", "二月", "三月"], "title": "每月營收",
                "path": str(tmp_path)})
    assert bar.success and bar.verified, bar.error_message
    png = bar.data["local_path"]
    assert png.endswith("每月營收.png") and "長條圖" in bar.summary
    with Image.open(png) as img:
        pixels = np.asarray(img.convert("RGB"))
    # Drawn, not blank: the bars are in the palette's first colour.
    assert ((abs(pixels.astype(int) - (46, 117, 182)).sum(axis=2)) < 30).mean() > 0.02

    line = _run({"kind": "折線", "series": [{"name": "台北", "values": [20, 22, 25]},
                                            {"name": "高雄", "values": [26, 27, 29]}],
                 "labels": ["週一", "週二", "週三"], "title": "氣溫", "path": str(tmp_path)})
    assert line.success and line.data["kind"] == "line"
    pie = _run({"kind": "pie", "values": "40、35、25", "labels": "房租、伙食、其他",
                "title": "支出比例", "path": str(tmp_path)})
    assert pie.success and pie.data["labels"] == ["房租", "伙食", "其他"]

    assert not _run({"values": ["一百", 3]}).success                      # never guesses a number
    assert not _run({"kind": "pie", "values": [5, -2]}).success
    manifest.record([{"tool_name": "make_chart",
                      "test_name": "test_numbers_become_a_bar_line_and_pie_chart", "passed": True}])
