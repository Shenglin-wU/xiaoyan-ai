"""create_video against the real Veo API. Each run bills one clip, so it runs only when
asked for, never as part of an ordinary test run:

    XIAOYAN_FORCE_FERNET=0 XIAOYAN_PAID_TESTS=1 pytest tests/integration/test_create_video_paid.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.agent import executor
from app.tools import manifest

pytestmark = pytest.mark.skipif(os.environ.get("XIAOYAN_PAID_TESTS") != "1",
                                reason="bills a Veo clip; set XIAOYAN_PAID_TESTS=1")


def test_create_video_veo_paid():
    r = executor.run_tool("create_video", {
        "prompt": "一隻橘色的貓在台灣的公園草地上慢慢散步，午後陽光，電影感",
        "seconds": 4, "aspect_ratio": "16:9"}, confirmed=False)
    assert r.success and r.executed and r.verified, r.summary
    out = Path(r.data["local_path"])
    assert out.exists() and out.stat().st_size > 100_000 and r.data["mime_type"] == "video/mp4"
    from app.media import video_editor

    measured = video_editor.probe(out)
    assert 3.0 <= (measured["duration"] or 0) <= 9.0
    manifest.record([{"tool_name": "create_video", "test_name": "test_create_video_veo_paid",
                      "passed": True}])
