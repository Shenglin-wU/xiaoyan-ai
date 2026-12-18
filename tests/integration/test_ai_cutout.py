"""AI background removal that ships (app.media.ai_cutout): the model is installed through
the confirm-gated cutout_engine_install, then remove_background uses it for a figure on a
busy background - the solid-colour method cannot separate that.

The model download (179 MB) is not repeated in tests: the copy this machine installed is
used when present, otherwise the test is skipped."""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from app import paths
from app.agent import executor
from app.media import ai_cutout
from app.tools import manifest

_PROJECT_MODEL = Path(__file__).resolve().parents[2] / "runtime" / "image_engines" / "cutout" / \
    f"{ai_cutout.MODEL_NAME}.onnx"

pytestmark = pytest.mark.skipif(not (ai_cutout.runtime_ok() and _PROJECT_MODEL.is_file()),
                                reason="onnxruntime or the downloaded cutout model is missing")


def _figure(path: Path) -> Path:
    rng = np.random.default_rng(3)
    bg = (rng.random((720, 960, 3)) * 60 + np.linspace(80, 180, 960)[None, :, None]).astype("uint8")
    img = Image.fromarray(bg).filter(ImageFilter.GaussianBlur(2))
    d = ImageDraw.Draw(img)
    d.ellipse([400, 120, 560, 280], fill=(225, 180, 150))
    d.rounded_rectangle([340, 270, 620, 700], 60, fill=(200, 40, 50))
    img.save(path)
    return path


def test_status_install_and_a_busy_background_removed(monkeypatch):
    status = executor.run_tool("cutout_engine_status", {}, confirmed=False)
    assert status.success and "還沒裝" in status.summary                      # a fresh data root

    # Installing: the real installer, its download replaced by a copy of the model here.
    monkeypatch.setattr(ai_cutout, "_download",
                        lambda url, to, progress: (shutil.copyfile(_PROJECT_MODEL, to), progress(1, 1)))
    assert ai_cutout.install() == {"ok": True}
    assert ai_cutout.available()
    assert "裝好了" in executor.run_tool("cutout_engine_status", {}, confirmed=False).summary

    folder = paths.UPLOADS_PATH / "cutout"
    folder.mkdir(parents=True, exist_ok=True)
    photo = _figure(folder / "figure.jpg")
    r = executor.run_tool("remove_background", {"path": str(photo), "mode": "ai"}, confirmed=False)
    assert r.success and r.verified, r.error_message
    assert r.data["method"] == "ai" and any(e.startswith("ai_isnet") for e in r.verification_evidence)
    alpha = np.asarray(Image.open(r.data["local_path"]))[:, :, 3]
    assert alpha[200, 480] > 200 and alpha[20, 20] < 30                     # the head kept, the corner gone
    manifest.record([{"tool_name": t, "test_name": "test_status_install_and_a_busy_background_removed",
                      "passed": True} for t in ("cutout_engine_status", "cutout_engine_install")])


def test_installing_asks_first():
    from app.agent import safety

    verdict = safety.evaluate("cutout_engine_install", {})
    assert verdict.get("requires_confirmation") and "179 MB" in verdict.get("summary", "")
