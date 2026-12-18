"""Pictures for print, through the real executor, on real image files.

「我們在另一個對話有把圖片優化的功能…整合到小言內」 - the owner's photo tools
(clarity for posters without AI, photo enlarging that keeps cut-outs clean,
illustration denoise, vector tracing, print-size check, the AI engine) as 小言's tools.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app import paths
from app.agent import executor
from app.tools import manifest

FONT = Path(r"C:\Windows\Fonts\msjhbd.ttc")


def _run(name, args, confirmed=False):
    return executor.run_tool(name, args, confirmed=confirmed)


@pytest.fixture()
def folder():
    d = paths.UPLOADS_PATH / "image_test"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _poster(path: Path) -> Path:
    img = Image.new("RGB", (1200, 500), "white")
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(str(FONT), 80) if FONT.exists() else ImageFont.load_default()
    d.text((60, 60), "全台 2026 歲末特賣", font=font, fill="black")
    d.text((60, 260), "洽詢專線 02-1234-5678", font=font, fill=(20, 40, 120))
    # A poster that went through a low-res export: shrunk, blurred, saved as JPG.
    small = img.resize((600, 250), Image.BILINEAR).filter(ImageFilter.GaussianBlur(0.8))
    small.save(path, quality=80)
    return path


def _cutout(path: Path) -> Path:
    rgba = np.zeros((300, 240, 4), np.uint8)
    rgba[..., :3] = np.random.default_rng(1).integers(0, 255, (300, 240, 3))    # junk under alpha 0
    yy, xx = np.mgrid[:300, :240]
    inside = ((yy - 150) / 120) ** 2 + ((xx - 120) / 90) ** 2 < 1
    rgba[inside, :3] = (200, 160, 120)
    rgba[inside, 3] = 255
    Image.fromarray(rgba, "RGBA").save(path)
    return path


def _illustration(path: Path) -> Path:
    img = Image.new("RGB", (400, 400), (250, 230, 200))
    d = ImageDraw.Draw(img)
    d.ellipse((80, 80, 320, 320), fill=(240, 120, 60), outline=(40, 30, 30), width=6)
    d.rectangle((150, 170, 250, 230), fill=(60, 140, 220))
    arr = np.asarray(img).astype(np.int16)
    noisy = arr + np.random.default_rng(2).integers(-12, 12, arr.shape)      # blotchy AI noise
    Image.fromarray(noisy.clip(0, 255).astype(np.uint8)).save(path)
    return path


def test_a_poster_is_made_clear_without_changing_its_words(folder):
    src = _poster(folder / "海報.jpg")
    r = _run("image_enhance", {"images": [str(src)], "scale": 2})
    assert r.success and r.verified, r.error_message
    row = r.data["results"][0]
    assert row["kind"] == "poster" and (row["new_width"], row["new_height"]) == (1200, 500)
    out = Path(r.data["local_path"])
    from app.media import picture_home

    # Sent to 小言 (its uploads): the result goes where the owner can find it.
    assert out.exists() and out.suffix == ".png" and out.parent == picture_home()
    with Image.open(out) as im:
        assert round(im.info["dpi"][0]) == 300
    assert "文字檢查" in r.summary and "不用 AI" in r.summary
    assert Image.open(src).size == (600, 250)                        # the original is untouched
    manifest.record([{"tool_name": "image_enhance",
                      "test_name": "test_a_poster_is_made_clear_without_changing_its_words",
                      "passed": True}])


def test_a_cutout_photo_keeps_its_transparency_and_loses_the_junk(folder):
    src = _cutout(folder / "人物去背.png")
    r = _run("image_enhance", {"images": [str(src)], "kind": "photo", "print_cm": 10})
    assert r.success, r.error_message
    out = Image.open(r.data["local_path"])
    assert out.mode == "RGBA" and max(out.size) == round(10 / 2.54 * 300)
    arr = np.asarray(out).astype(np.int32)
    edge = arr[(arr[..., 3] > 0) & (arr[..., 3] < 200)]
    # Under the soft edge the colour comes from the person, not the random junk.
    assert edge.size and np.abs(edge[:, :3].mean(0) - (200, 160, 120)).max() < 40
    assert "去背邊緣的彩色雜訊已清掉" in r.summary


def test_an_illustration_is_cleaned_without_changing_colours(folder):
    src = _illustration(folder / "插畫.png")
    r = _run("image_enhance", {"images": [str(src)], "kind": "illustration", "denoise": 5})
    assert r.success, r.error_message
    row = r.data["results"][0]
    assert row["colour_change_pct"] < 3 and row["edge_correlation"] > 0.8


def test_an_illustration_becomes_a_scalable_vector(folder):
    src = _illustration(folder / "logo.png")
    r = _run("image_vectorize", {"images": [str(src)], "colors": 6, "speckle": 8})
    assert r.success and r.verified, r.error_message
    svg = Path(r.data["local_path"]).read_text(encoding="utf-8")
    assert "viewBox=\"0 0 400 400\"" in svg and svg.count("<path") > 3
    manifest.record([{"tool_name": "image_vectorize",
                      "test_name": "test_an_illustration_becomes_a_scalable_vector", "passed": True}])


def test_is_it_big_enough_to_print(folder):
    src = _poster(folder / "小圖.jpg")
    r = _run("print_size_check", {"images": [str(src)], "paper": "A4"})
    assert r.success and not r.data["checks"][0]["enough"]
    assert r.data["checks"][0]["needed_dpi"] == 300 and "放大約" in r.summary
    big = r.data["checks"][0]
    assert (big["width_cm"], big["height_cm"]) == (29.7, 21.0)       # landscape picture, landscape A4
    banner = _run("print_size_check", {"images": [str(src)], "width_cm": 300, "distance_m": 10})
    assert banner.data["checks"][0]["needed_dpi"] < 60
    manifest.record([{"tool_name": "print_size_check",
                      "test_name": "test_is_it_big_enough_to_print", "passed": True}])


def test_ai_is_refused_for_pictures_with_words_and_missing_engine_is_said(folder, monkeypatch):
    from app.media import image_ai

    poster = _poster(folder / "ai海報.jpg")
    monkeypatch.setattr(image_ai, "available", lambda: False)
    missing = _run("image_ai_enhance", {"images": [str(poster)], "mode": "face"})
    assert missing.error_type == "image_ai_engine_not_installed" and "1 GB" in missing.error_message

    monkeypatch.setattr(image_ai, "available", lambda: True)
    calls = []
    monkeypatch.setattr(image_ai, "run", lambda *a, **k: calls.append(a) or {"ok": False})
    refused = _run("image_ai_enhance", {"images": [str(poster)], "mode": "upscale"})
    assert not refused.success and "錯字" in refused.error_message and not calls

    status = _run("image_ai_engine_status", {})
    assert status.success
    manifest.record([{"tool_name": "image_ai_enhance",
                      "test_name": "test_ai_is_refused_for_pictures_with_words_and_missing_engine_is_said",
                      "passed": True},
                     {"tool_name": "image_ai_engine_status",
                      "test_name": "test_ai_is_refused_for_pictures_with_words_and_missing_engine_is_said",
                      "passed": True}])


def test_installing_the_engine_asks_first(monkeypatch):
    from app.media import image_ai

    asked = _run("image_ai_engine_install", {})
    assert asked.needs_confirmation and not asked.executed
    started = []
    monkeypatch.setattr(image_ai, "start_install", lambda: started.append(1) or {"state": "running"})
    monkeypatch.setattr(image_ai, "install_status", lambda: {"state": "not_installed"})
    go = _run("image_ai_engine_install", {}, confirmed=True)
    assert go.success and started
    manifest.record([{"tool_name": "image_ai_engine_install",
                      "test_name": "test_installing_the_engine_asks_first", "passed": True}])


def test_a_picture_in_the_owners_folder_gets_a_clear_copy_beside_it(tmp_path, monkeypatch):
    from app.files import workspace_policy

    monkeypatch.setattr(workspace_policy, "can_create_new", lambda p: str(p).startswith(str(tmp_path)))
    src = _poster(tmp_path / "DM.jpg")
    r = _run("image_enhance", {"images": [str(tmp_path)]})            # a whole folder
    assert r.success, r.error_message
    out = Path(r.data["local_path"])
    assert out.parent == tmp_path / "清晰化後" and out.name.startswith("DM_清晰")
    assert src.exists()
