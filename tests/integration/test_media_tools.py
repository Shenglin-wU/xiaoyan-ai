"""Real remove_background integration test.

Synthesises a white-background image with a red square, runs remove_background
through the executor, and asserts the corners became transparent while the subject
stayed opaque, that a real PNG was written, and that an out-of-bounds path is refused.
Records the manifest on pass so the tool is exposed.
"""

from __future__ import annotations

import pytest

from app.agent import executor
from app.tools import manifest, media

pytestmark = pytest.mark.skipif(not media._available(), reason="Pillow/numpy required")


def _run(name, args):
    return executor.run_tool(name, args)


def test_remove_background_transparent_corners_and_manifest():
    import numpy as np
    from PIL import Image

    from app import paths
    paths.UPLOADS_PATH.mkdir(parents=True, exist_ok=True)
    arr = np.full((100, 100, 3), 255, dtype=np.uint8)      # 白底
    arr[30:70, 30:70] = [200, 0, 0]                        # 中央紅色方塊(主體)
    src = paths.UPLOADS_PATH / "test_bg.png"
    Image.fromarray(arr, "RGB").save(str(src))

    r = _run("remove_background", {"path": str(src), "mode": "solid"})
    assert r.success and r.executed and r.verified
    out = np.array(Image.open(r.data["local_path"]).convert("RGBA"))
    assert out[0, 0, 3] == 0 and out[0, 99, 3] == 0        # 角落 → 透明
    assert out[50, 50, 3] == 255                           # 主體 → 不透明
    assert 0.2 < r.data["removed_ratio"] < 0.95

    # 允許邊界外的路徑 → 拒絕
    bad = _run("remove_background", {"path": "C:/Windows/System32/nope.png"})
    assert not bad.success

    manifest.record([{"tool_name": "remove_background",
                      "test_name": "test_remove_background_transparent_corners_and_manifest",
                      "passed": True}])


@pytest.mark.skipif(not media._ai_available(), reason="rembg required")
def test_ai_remove_background_produces_transparent_png():
    """AI 去背(rembg/U²-Net):漸層背景+主體 → 輸出透明 PNG,主體保留。首次會下載模型。"""
    import numpy as np
    from PIL import Image

    from app import paths
    paths.UPLOADS_PATH.mkdir(parents=True, exist_ok=True)
    h = w = 160
    arr = np.zeros((h, w, 3), np.uint8)
    for y in range(h):                                     # 漸層背景(純色法擋不住)
        arr[y, :] = [int(255 * y / h), 90, int(255 * (1 - y / h))]
    yy, xx = np.ogrid[:h, :w]
    arr[(xx - 80) ** 2 + (yy - 80) ** 2 < 40 ** 2] = [245, 245, 245]   # 中央主體
    src = paths.UPLOADS_PATH / "test_ai_bg.png"
    Image.fromarray(arr, "RGB").save(str(src))

    r = _run("remove_background", {"path": str(src), "mode": "ai"})
    assert r.success and r.verified and r.data.get("method") == "ai", getattr(r, "error_type", r)
    out = np.array(Image.open(r.data["local_path"]).convert("RGBA"))
    assert out[..., 3].min() == 0 and out[..., 3].max() == 255   # 有透明也有不透明
    assert out[80, 80, 3] > 0                                    # 中央主體保留

    manifest.record([{"tool_name": "remove_background",
                      "test_name": "test_ai_remove_background_produces_transparent_png",
                      "passed": True}])
