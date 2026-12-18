"""The owner's photo methods, as 小言 runs them (pure parts; no AI engine, no OCR)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from app.media import image_ai, image_enhance as ie, ocr


def test_crisp_steepens_edges_without_a_halo():
    """No overshoot: every pixel stays between its neighbourhood's darkest and lightest."""
    # A blurred black-to-white edge: 0 0 0 40 128 215 255 255 255.
    edge = np.tile(np.array([0, 0, 0, 40, 128, 215, 255, 255, 255], np.float32), (5, 1))
    out = ie.crisp(edge, 0.6)
    assert out.min() >= 0 and out.max() <= 255
    assert out[2, 3] < 40 and out[2, 5] > 215                          # pushed apart: steeper
    flat = np.full((6, 6), 120, np.float32)
    assert np.allclose(ie.crisp(flat, 0.6), flat)                     # flat colour untouched


def test_unblurring_follows_how_blurred_the_picture_is():
    assert ie.deblur_dose(0.92) == 0.0                                # already sharp: leave it
    assert ie.deblur_dose(0.38) == 1.0                                # heavily blurred: full dose
    assert 0 < ie.deblur_dose(0.75) < 1


def test_the_size_asked_for():
    assert ie.target_scale((1000, 500), scale=2) == 2
    assert ie.target_scale((1000, 500), long_edge=3000) == 3
    # A3's long side, 42 cm, at 300 DPI is 4961 px.
    assert round(ie.target_scale((1000, 500), print_cm=42) * 1000) == 4961
    assert ie.target_scale((4000, 3000), scale=0.5) == 1.0           # never shrinks


def test_enough_to_print():
    a4 = ie.print_check((2480, 3508), 21.0, 29.7)
    assert a4["enough"] and a4["needed_dpi"] == 300
    small = ie.print_check((800, 1131), 21.0, 29.7)
    assert not small["enough"] and small["scale_needed"] > 3
    # A 3-metre banner seen from 10 m needs far fewer dots per inch.
    assert ie.print_check((3000, 1000), 300, distance_m=10)["needed_dpi"] < 60
    assert ie.dpi_for_distance(1.0) > ie.dpi_for_distance(5.0)


def test_an_svg_gets_a_viewbox(tmp_path):
    svg = tmp_path / "a.svg"
    svg.write_text('<svg width="400" height="300" xmlns="http://www.w3.org/2000/svg"><path d="M0 0"/></svg>',
                   encoding="utf-8")
    ie.add_viewbox(svg, 400, 300)
    text = svg.read_text(encoding="utf-8")
    assert 'viewBox="0 0 400 300"' in text and 'width="400"' not in text


def test_text_read_before_and_after_is_compared_line_by_line():
    same = ocr.compare(["全台 2026 歲末特賣"], ["全 台 2026 歲 末 特 賣"])
    assert same["similarity"] == 1.0 and not same["pairs"]
    blurred = ocr.compare(["冾詢專線024234巧678"], ["洽詢專線02-1234-5678", "全台"])
    assert blurred["pairs"] == [("冾詢專線024234巧678", "洽詢專線02-1234-5678")]
    assert ocr.has_text(["歲末特賣"]) and not ocr.has_text(["a"]) and not ocr.has_text(None)


def test_the_ai_engine_is_run_and_its_answer_read(tmp_path, monkeypatch):
    py = tmp_path / "python.exe"
    py.write_bytes(b"")
    monkeypatch.setenv("XIAOYAN_IMAGE_AI_PYTHON", str(py))
    monkeypatch.setenv("XIAOYAN_IMAGE_AI_MODELS", str(tmp_path / "models"))
    seen = {}

    def runner(cmd, timeout, cwd):
        seen.update(cmd=cmd, cwd=cwd)
        return "loading...\n" + json.dumps({"ok": True, "path": "x.png", "faces": 1})

    got = image_ai.run("face", tmp_path / "in.jpg", tmp_path / "out.jpg", {"fidelity": 0.4}, runner=runner)
    assert got["ok"] and got["faces"] == 1
    assert "--task" in seen["cmd"] and seen["cwd"] == tmp_path / "models"
    assert image_ai.run("face", tmp_path / "in.jpg", tmp_path / "o.jpg", {},
                        runner=lambda *a: "Traceback")["error"] == "bad_worker_output"
    monkeypatch.delenv("XIAOYAN_IMAGE_AI_PYTHON")
    assert image_ai.run("face", tmp_path / "in.jpg", tmp_path / "o.jpg", {})["error"] == "engine_not_installed"


class _Proc:
    def __init__(self, code=0, err=""):
        self.returncode, self.stderr, self.stdout = code, err, ""


def test_installing_goes_step_by_step_and_says_where_it_stopped(monkeypatch):
    monkeypatch.delenv("XIAOYAN_IMAGE_AI_PYTHON", raising=False)
    ran = []

    def pip(args):
        ran.append(args)
        if any("realesrgan" in a for a in args) and "-c" not in args:
            return _Proc(1, "ERROR: Could not find a version")
        return _Proc()

    assert not image_ai.install(pip_runner=pip)
    st = image_ai.install_status()
    assert st["state"] == "failed" and st["step"] == "下載影像 AI 套件" and "Could not" in st["error"]
    assert any("download.pytorch.org" in " ".join(a) for a in ran)
    assert not image_ai.available()

    def ok(args):
        if args[1:3] == ["-m", "venv"]:
            py = Path(args[-1]) / "Scripts" / "python.exe"
            py.parent.mkdir(parents=True, exist_ok=True)
            py.write_bytes(b"")
        return _Proc()

    try:
        assert image_ai.install(pip_runner=ok)
        assert image_ai.available() and image_ai.install_status()["state"] == "ready"
    finally:
        import shutil

        shutil.rmtree(image_ai.engine_root(), ignore_errors=True)   # no fake engine for later tests


def test_a_folder_windows_guards_sends_the_file_elsewhere_and_says_why(tmp_path, monkeypatch):
    """Controlled Folder Access refused Pictures as 「FileNotFoundError [WinError 2]」."""
    from app.files import protected_folders
    from app.tools import office

    guarded = tmp_path / "Pictures"
    fallback = tmp_path / "Downloads" / "小言作品"
    monkeypatch.setattr(protected_folders, "can_write_into",
                        lambda folder: not str(folder).startswith(str(guarded)))
    monkeypatch.setattr(protected_folders, "fallback_folder", lambda: fallback.mkdir(parents=True, exist_ok=True) or fallback)
    moved = protected_folders.place(guarded / "小言作品" / "海報_清晰.png")
    assert moved == fallback / "海報_清晰.png"
    assert "勒索軟體防護" in protected_folders.note_for(moved)
    assert "勒索軟體防護" in office._where(moved)
    free = tmp_path / "Desktop" / "a.png"
    assert protected_folders.place(free) == free and protected_folders.note_for(free) is None


def test_making_a_picture_clear_is_not_a_request_to_draw_one():
    from app.agent import image_assets as ia

    assert not ia.wants_image("那張歲末特賣海報好糊，幫我變清楚，要能印 A4")
    assert not ia.wants_image("店家插畫，幫我轉成向量圖")
    assert not ia.wants_image("這張圖畫質很糊幫我變清楚")
    assert ia.wants_image("幫我畫一張貓的圖")
    assert ia.wants_image("設計一張可以印刷、高解析度的海報")       # a new picture is still drawn


def test_installing_the_picture_engine_is_not_a_request_to_draw():
    from app.agent import image_assets as ia

    assert not ia.wants_image("幫我安裝圖片 AI 引擎")
    assert not ia.wants_image("圖片 AI 裝好了嗎")
    assert ia.wants_image("幫我畫一張安裝步驟的圖")
