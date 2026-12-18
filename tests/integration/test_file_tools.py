"""Real file-system tool integration tests.

Drives the file_* tools through the registry/executor against real temp
workspaces (registered in the DB with permission levels), asserting honest
executed/verified evidence and that the workspace + safety boundaries hold.
On pass, records the tool-contract manifest so the startup validator has real
per-tool evidence for the current app version.
"""

from __future__ import annotations

from pathlib import Path

from app.agent import executor
from app.db import database
from app.tools import manifest


def _run(name, args=None, confirmed=False, roots=None):
    return executor.run_tool(name, args or {}, confirmed=confirmed, allowed_roots=roots)


def _ws(tmp_path: Path, level: str) -> str:
    d = tmp_path / level
    d.mkdir(parents=True, exist_ok=True)
    database.init_db()
    database.add_workspace(f"test-{level}", str(d), level)
    return str(d)


def test_file_tools_full_flow_and_manifest(tmp_path):
    out = _ws(tmp_path, "output")
    roots = [out]

    # create directory
    sub = str(Path(out) / "reports")
    r = _run("file_create_directory", {"path": sub}, roots=roots)
    assert r.success and r.verified and "directory_exists" in r.verification_evidence

    # write
    f = str(Path(sub) / "today.txt")
    w = _run("file_write", {"path": f, "content": "今天的工作整理"}, roots=roots)
    assert w.success and w.verified and "file_exists" in w.verification_evidence

    # read back
    rd = _run("file_read", {"path": f}, roots=roots)
    assert rd.success and rd.data["content"] == "今天的工作整理"

    # auto-version on existing (no overwrite flag) — never silently overwrites
    w2 = _run("file_write", {"path": f, "content": "v2"}, roots=roots)
    assert w2.success and w2.data["versioned"] and w2.data["path"] != f

    # info
    info = _run("file_get_info", {"path": f}, roots=roots)
    assert info.success and info.data["exists"] and info.data["size"] is not None

    # copy
    cp = str(Path(sub) / "copy.txt")
    c = _run("file_copy", {"src": f, "dst": cp}, roots=roots)
    assert c.success and "destination_exists" in c.verification_evidence

    # move
    moved = str(Path(out) / "moved.txt")
    m = _run("file_move", {"src": cp, "dst": moved}, roots=roots)
    assert m.success and "source_gone" in m.verification_evidence

    # rename
    rn = _run("file_rename", {"path": moved, "new_name": "renamed.txt"}, roots=roots)
    assert rn.success and Path(rn.data["dst"]).name == "renamed.txt"

    # list + search
    li = _run("file_list", {"path": out}, roots=roots)
    assert li.success and li.data["count"] >= 1
    sr = _run("file_search", {"root": out, "query": "renamed"}, roots=roots)
    assert sr.success and sr.data["count"] >= 1

    # recycle bin requires confirmation: unconfirmed -> not executed
    target = rn.data["dst"]
    pending = _run("file_move_to_recycle_bin", {"path": target}, confirmed=False, roots=roots)
    assert not pending.success and pending.needs_confirmation
    assert Path(target).exists()  # nothing happened without confirmation
    # confirmed -> moved to recycle bin (verified gone)
    rec = _run("file_move_to_recycle_bin", {"path": target}, confirmed=True, roots=roots)
    assert rec.success and "original_path_gone" in rec.verification_evidence
    assert not Path(target).exists()

    manifest.record([{"tool_name": t, "test_name": "test_file_tools_full_flow_and_manifest",
                      "passed": True} for t in [
        "file_create_directory", "file_write", "file_read", "file_get_info",
        "file_copy", "file_move", "file_rename", "file_list", "file_search",
        "file_move_to_recycle_bin"]])


def test_read_only_workspace_blocks_writes(tmp_path):
    ro = _ws(tmp_path, "read_only")
    existing = Path(ro) / "given.txt"
    existing.write_text("唯讀", encoding="utf-8")
    # reading is allowed
    rd = _run("file_read", {"path": str(existing)}, roots=[ro])
    assert rd.success and rd.data["content"] == "唯讀"
    # writing into a read_only workspace is refused honestly
    w = _run("file_write", {"path": str(Path(ro) / "new.txt"), "content": "x"}, roots=[ro])
    assert not w.success and "read_only" in w.error_type


def test_unauthorized_path_is_refused(tmp_path):
    out = _ws(tmp_path, "output")
    # A path outside any workspace must be refused (safety: outside_workspace).
    outside = str(tmp_path / "outside" / "x.txt")
    w = _run("file_write", {"path": outside, "content": "x"}, roots=[out])
    assert not w.success
    assert w.error_type in ("blocked_by_safety", "path_not_in_authorized_workspace")


def test_protected_path_is_blocked(tmp_path):
    out = _ws(tmp_path, "output")
    from app import paths

    # 小言's own source code is forbidden even if someone points a tool at it.
    target = str(paths.PROJECT_ROOT / "app" / "main.py")
    w = _run("file_write", {"path": target, "content": "x"}, roots=[out, str(paths.PROJECT_ROOT)])
    assert not w.success and w.error_type == "blocked_by_safety"
