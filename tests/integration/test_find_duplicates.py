"""Finding duplicate files by content, through the real executor, in a temporary
workspace. Read-only: nothing is moved or deleted.
"""

from __future__ import annotations

from pathlib import Path

from app.agent import executor
from app.db import database
from app.tools import manifest


def test_duplicates_are_found_by_content_not_by_name(tmp_path):
    folder = tmp_path / "read_only"
    (folder / "sub").mkdir(parents=True)
    database.init_db()
    database.add_workspace("test-dups", str(folder), "read_only")
    (folder / "a.jpg").write_bytes(b"same-bytes" * 50)
    (folder / "a (1).jpg").write_bytes(b"same-bytes" * 50)
    (folder / "sub" / "copy-of-a.jpg").write_bytes(b"same-bytes" * 50)
    (folder / "b.jpg").write_bytes(b"other-byte" * 50)   # same size, different content
    (folder / "note.txt").write_text("keep", encoding="utf-8")
    before = sorted(str(p) for p in folder.rglob("*"))

    r = executor.run_tool("file_find_duplicates", {"folder": str(folder)},
                          confirmed=False, allowed_roots=[str(folder)])
    assert r.success and r.verified and not r.needs_confirmation, (r.error_type, r.error_message)
    assert len(r.data["groups"]) == 1
    names = sorted(Path(p).name for p in r.data["groups"][0])
    assert names == ["a (1).jpg", "a.jpg", "copy-of-a.jpg"]
    assert "b.jpg" not in r.summary
    assert sorted(str(p) for p in folder.rglob("*")) == before, "nothing moved or deleted"

    manifest.record([{"tool_name": "file_find_duplicates",
                      "test_name": "test_duplicates_are_found_by_content_not_by_name", "passed": True}])
