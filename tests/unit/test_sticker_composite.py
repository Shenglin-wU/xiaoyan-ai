"""Module B — auto-composite a transparent brand sticker onto the draft image.

Sticker lands bottom-right; the SOCIAL_STICKER_ENABLED switch turns it off; any
problem silently yields the original image (a task never fails for a sticker)."""

from __future__ import annotations

import io

from PIL import Image

from app.agent import image_assets


def _base_png(color=(240, 245, 250)) -> bytes:
    img = Image.new("RGB", (600, 400), color)
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def test_sticker_composited_bottom_right(monkeypatch):
    monkeypatch.setenv("SOCIAL_STICKER_ENABLED", "true")
    base = _base_png()
    out = image_assets._composite_sticker(base, topic="房市趨勢")
    assert out != base  # something was drawn

    before = Image.open(io.BytesIO(base)).convert("RGB")
    after = Image.open(io.BytesIO(out)).convert("RGB")
    # bottom-right region changed; top-left did not
    assert after.getpixel((560, 360)) != before.getpixel((560, 360))
    assert after.getpixel((20, 20)) == before.getpixel((20, 20))


def test_sticker_disabled_returns_original(monkeypatch):
    monkeypatch.setenv("SOCIAL_STICKER_ENABLED", "false")
    base = _base_png()
    assert image_assets._composite_sticker(base, topic="房市趨勢") == base


def test_missing_sticker_silently_skips(monkeypatch):
    monkeypatch.setenv("SOCIAL_STICKER_ENABLED", "true")
    monkeypatch.setattr(image_assets, "_sticker_path_for", lambda topic: None)
    base = _base_png()
    assert image_assets._composite_sticker(base, topic="x") == base


def test_theme_sticker_selection_exists():
    # placeholder assets ship for each theme + default
    assert image_assets._sticker_path_for("房市趨勢").name == "real_estate.png"
    assert image_assets._sticker_path_for("中秋節").name == "festival.png"
    assert image_assets._sticker_path_for("隨意主題").name == "default.png"


def test_create_social_image_still_contract(monkeypatch):
    monkeypatch.setenv("SOCIAL_STICKER_ENABLED", "true")
    monkeypatch.setattr(image_assets, "_ai_png", lambda topic: None)  # local path
    res = image_assets.create_social_image("modB-test", topic="房市趨勢")
    assert set(res) == {"artifact_id", "name", "mime_type", "prompt", "local_path"}
