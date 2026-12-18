"""photos_to_jpg through the real executor on this machine: real HEIC files (written by the
same library iPhones' photos are read with) in a workspace of the test's own."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from app.agent import executor
from app.db import database
from app.tools import manifest


def test_a_folder_of_heic_photos_to_jpg(tmp_path):
    from pillow_heif import register_heif_opener

    register_heif_opener()
    folder = tmp_path / "手機照片"
    folder.mkdir()
    for i in range(3):
        Image.new("RGB", (400, 300), (40 * i, 120, 200)).save(folder / f"IMG_{i:04d}.HEIC")
    database.init_db()
    database.add_workspace("test-photos", str(tmp_path), "output")
    res = executor.run_tool("photos_to_jpg", {"folder": str(folder)}, allowed_roots=[str(tmp_path)])
    assert res.success and res.verified, res.error_message or res.summary
    jpgs = sorted(p.name for p in folder.glob("*.jpg"))
    assert jpgs == ["IMG_0000.jpg", "IMG_0001.jpg", "IMG_0002.jpg"]
    with Image.open(folder / "IMG_0001.jpg") as im:
        assert im.format == "JPEG" and im.size == (400, 300)
    assert len(list(folder.glob("*.HEIC"))) == 3
    manifest.record([{"tool_name": "photos_to_jpg", "test_name": "test_a_folder_of_heic_photos_to_jpg",
                      "passed": True}])
