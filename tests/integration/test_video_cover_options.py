"""Three covers to choose from (owner, 2026-10-20: 一次給三張縮圖讓你挑).

Real edits through the executor on synthetic clips of three different colours: each
cover is a different moment, wears a different lettering, carries its own title when
given one, and is a real PNG on disk; asked for covers alone, the film is not re-cut.
"""

from __future__ import annotations

from pathlib import Path

import av
import pytest
from PIL import Image

from app import paths
from app.agent import executor
from app.tools import manifest

from tests.integration.test_video_tools import _clip

pytestmark = pytest.mark.skipif("libx264" not in av.codecs_available, reason="no H.264 encoder")


@pytest.fixture()
def three(monkeypatch):
    from app.media import cover

    monkeypatch.setattr(cover, "heads_by_sight", lambda pic: [])   # no vision call in tests
    folder = paths.UPLOADS_PATH / "video_covers"
    folder.mkdir(parents=True, exist_ok=True)
    return [_clip(folder / f"c{i}.mp4", 2, color)
            for i, color in enumerate([(220, 60, 40), (40, 160, 220), (240, 220, 60)])]


def test_three_covers_each_a_different_moment_and_title(three):
    r = executor.run_tool("video_edit", {
        "clips": [{"path": str(p)} for p in three], "edit_style": "clean", "name": "covers",
        "cover_options": 3, "cover_titles": ["第一個標題", "完全不同的／第二個鉤子", "第三種說法"]},
        confirmed=False)
    assert r.success, r.error_message
    covers = [f["local_path"] for f in r.data["extra_files"] if f["local_path"].endswith(".png")]
    assert len(covers) == 3, covers
    pictures = [Image.open(c).convert("RGB") for c in covers]
    corners = {p.resize((8, 8)).getpixel((0, 7)) for p in pictures}
    assert len(corners) == 3                                   # three different moments
    assert "做了 3 張封面讓你挑" in r.summary and "完全不同的／第二個鉤子"[:6] in r.summary
    manifest.record([{"tool_name": "video_edit",
                      "test_name": "test_three_covers_each_a_different_moment_and_title", "passed": True}])


def test_covers_alone_do_not_cut_the_film_again(three):
    film = executor.run_tool("video_edit", {"clips": [{"path": str(p)} for p in three],
                                            "edit_style": "clean", "name": "film_for_covers", "cover": False},
                             confirmed=False)
    assert film.success, film.error_message
    made = Path(film.data["local_path"]).stat().st_mtime
    r = executor.run_tool("video_edit", {"revise_last": True, "cover_options": 3, "title": "封面標題"},
                          confirmed=False)
    assert r.success, r.error_message
    assert len(r.data["covers"]) == 3 and "影片本身沒有重剪" in r.summary
    assert Path(film.data["local_path"]).stat().st_mtime == made
