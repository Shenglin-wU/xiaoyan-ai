"""CPU visual template fallback: find a social composer pill in a screenshot without
DOM/UIA or a vision model. It is shape-based, not fixed-coordinate."""

from __future__ import annotations

from PIL import Image, ImageDraw

from app.browser import visual_template_locator as vtl


def test_locates_center_social_composer_pill(tmp_path):
    img = Image.new("RGB", (1200, 700), (255, 255, 255))
    d = ImageDraw.Draw(img)
    # Browser/search/sidebar gray pills that should be ignored.
    d.rounded_rectangle([30, 24, 250, 62], radius=18, fill=(240, 242, 245))
    d.rounded_rectangle([40, 420, 260, 458], radius=18, fill=(240, 242, 245))
    # Real feed composer.
    d.rounded_rectangle([420, 100, 790, 142], radius=20, fill=(240, 242, 245))
    path = tmp_path / "fb.png"
    img.save(path)

    out = vtl.locate(str(path), goal="幫我發文，找發文框")

    assert out["available"] is True
    target = out["clickable_targets"][0]
    assert target["id"] == "template:social_composer"
    x1, y1, x2, y2 = target["bounds"]
    assert 410 <= x1 <= 430
    assert 95 <= y1 <= 110
    assert 780 <= x2 <= 805
    assert 135 <= y2 <= 150


def test_ignores_template_when_goal_is_not_composer(tmp_path):
    img = Image.new("RGB", (1000, 600), (245, 246, 247))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([340, 100, 700, 140], radius=20, fill=(240, 242, 245))
    path = tmp_path / "search.png"
    img.save(path)

    out = vtl.locate(str(path), goal="查資料")

    assert out["available"] is False
