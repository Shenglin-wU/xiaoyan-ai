"""A finished film 小言 made is marked wherever footage is listed (owner, 2026-10-20: 1-4做).

A folder of footage is also where finished films are saved (「存回同一個資料夾」), and a
finished film carries its subtitles and title in the picture: taken for footage, they
come along. Real edit through the executor, then the real listings.
"""

from __future__ import annotations

from pathlib import Path

import av
import pytest

from app import paths
from app.agent import executor

from tests.integration.test_video_tools import _clip

pytestmark = pytest.mark.skipif("libx264" not in av.codecs_available, reason="no H.264 encoder")


def test_a_finished_film_is_marked_in_folder_and_video_listings():
    folder = paths.UPLOADS_PATH / "footage_with_a_film"
    folder.mkdir(parents=True, exist_ok=True)
    raw = _clip(folder / "raw.mp4", 2, (200, 80, 40))
    film = executor.run_tool("video_edit", {"clips": [{"path": str(raw)}], "edit_style": "clean",
                                            "path": str(folder), "name": "成品", "cover": False},
                             confirmed=False)
    assert film.success, film.error_message
    made = Path(film.data["local_path"])
    assert made.parent == folder

    listed = executor.run_tool("file_list", {"path": str(folder)}, confirmed=False)
    assert listed.success
    marks = {Path(e["path"]).name: bool(e.get("made_by_xiaoyan")) for e in listed.data["entries"]}
    assert marks[made.name] and not marks["raw.mp4"]
    assert "小言剪好的成品" in listed.summary and made.name in listed.summary

    info = executor.run_tool("video_info", {"paths": [str(raw), str(made)]}, confirmed=False)
    assert info.success
    rows = {Path(r["path"]).name: r["made_by_xiaoyan"] for r in info.data["videos"]}
    assert rows == {"raw.mp4": False, made.name: True}
    assert "不要拿來當素材" in info.summary
