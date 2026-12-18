"""Numbered marks on the screenshot (Set-of-Mark idea, MIT; 2026-10-22, GitHub item 2):
the vision model answers with a box number and the click uses that control's own box."""

from __future__ import annotations

import io
import json

from PIL import Image

from app.browser import page_visual_observer, vision_observer


def _shot(tmp_path):
    p = tmp_path / "shot.png"
    Image.new("RGB", (800, 600), "white").save(p)
    return str(p)


MARKS = [{"bounds": [10, 10, 110, 40], "name": "搜尋"}, {"bounds": [200, 300, 260, 330], "name": ""},
         {"bounds": [400, 500, 520, 540], "name": "登入"}]


def test_the_marked_answer_uses_the_controls_own_box(tmp_path):
    prompts = []

    def ask(b64, mime, prompt):
        prompts.append(prompt)
        return json.dumps({"page_type": "search", "clickable_targets": [
            {"mark": 2, "label": "放大鏡圖示", "role": "button", "confidence": 0.9},
            {"mark": 9, "label": "不存在的框"},
            {"bounds": [500, 500, 600, 600], "label": "沒框的按鈕", "role": "button"}]})

    obs = vision_observer.observe(_shot(tmp_path), goal="搜尋", vision_call=ask, marks=MARKS)
    assert obs["reason"] == "ok_marked" and len(prompts) == 1 and "編號" in prompts[0]
    first = obs["clickable_targets"][0]
    assert first["bounds"] == [200, 300, 260, 330] and first["label"] == "放大鏡圖示" and first["marked"]
    assert obs["clickable_targets"][1]["bounds"] == [400, 300, 480, 360]      # 0-1000 -> pixels
    assert len(obs["clickable_targets"]) == 2                                 # mark 9 dropped


def test_an_unusable_marked_answer_falls_back_to_the_plain_look(tmp_path):
    calls = []

    def ask(b64, mime, prompt):
        calls.append(prompt)
        if "編號" in prompt:
            return "我看不太出來"
        return json.dumps({"page_type": "x", "clickable_targets": [{"label": "按鈕", "bounds": [0, 0, 500, 500]}]})

    obs = vision_observer.observe(_shot(tmp_path), vision_call=ask, marks=MARKS)
    assert len(calls) == 2 and obs["reason"] == "ok" and obs["clickable_targets"][0]["bounds"] == [0, 0, 400, 300]


def test_too_few_marks_means_the_plain_look(tmp_path):
    calls = []
    vision_observer.observe(_shot(tmp_path), vision_call=lambda b, m, p: calls.append(p) or "{}",
                            marks=MARKS[:2])
    assert len(calls) == 1 and "編號" not in calls[0]


def test_numbers_are_drawn_on_the_shot(tmp_path):
    data = open(_shot(tmp_path), "rb").read()
    out = Image.open(io.BytesIO(vision_observer.draw_marks(data, MARKS)))
    assert out.getpixel((10, 25)) != (255, 255, 255)            # the box edge is there


def test_marks_are_converted_from_screen_to_screenshot_pixels(monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(bridge, "page_elements_for_window", lambda h, attempts=1: {"elements": [
        {"role": "button", "name": "發佈", "bounds": [1100, 700, 1200, 740], "visible": True},
        {"role": "text", "name": "說明", "bounds": [1000, 600, 1300, 620], "visible": True},
        {"role": "link", "name": "x", "bounds": [1000, 600, 1003, 603], "visible": True}]})
    cap = {"origin": (1000, 500), "size": (800, 600), "image_size": (400, 300)}
    assert page_visual_observer.marks_for("1", cap) == [
        {"bounds": [50, 100, 100, 120], "name": "發佈", "role": "button"}]
