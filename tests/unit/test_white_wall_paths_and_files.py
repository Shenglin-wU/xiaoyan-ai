"""Holes in the file white-wall found by review, each reproduced here.

- move / copy with overwrite=true replaced a file with no question and no way back;
- file_move_many slipped under the per-task bulk counter;
- 「..」, 8.3 short names, UNC admin shares and \\?\ walked past the path checks;
- the folders ABOVE protected data (project root, data root) could be moved or
  recycled, and the Fernet key folder was not protected at all;
- zipping a folder packed the .ssh key and .env files inside it;
- desktop_open_path ran .hta / .py / .cpl / .url … as 「open a file」;
- undo copied a backup over a file edited again since;
- recycling on a drive with no Recycle Bin deleted for good while claiming otherwise.

Nothing here touches a real user file, window or drive: everything lives under
pytest's tmp_path, and every destructive primitive is stubbed.
"""

from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

import pytest

from app import paths
from app.agent import executor, safety
from app.files import service, undo_journal
from app.tools import registry, results


@pytest.fixture(autouse=True)
def _isolated_undo(monkeypatch, tmp_path):
    monkeypatch.setattr(undo_journal, "_root", lambda: tmp_path / "_undo")


# ---------------------------------------------------------------- 1. overwrite
def test_move_or_copy_with_overwrite_asks_first(tmp_path):
    src, dst = tmp_path / "a.txt", tmp_path / "b.txt"
    src.write_text("new")
    dst.write_text("old")
    for tool in ("file_move", "file_copy"):
        v = safety.evaluate(tool, {"src": str(src), "dst": str(dst), "overwrite": True},
                            allowed_roots=[str(tmp_path)])
        assert v["allow"] and v["requires_confirmation"] and v["risk"] == "medium", tool
    plain = safety.evaluate("file_move", {"src": str(src), "dst": str(dst)},
                            allowed_roots=[str(tmp_path)])
    assert not plain["requires_confirmation"]


def test_an_overwriting_move_is_undone_completely(tmp_path):
    src, dst = tmp_path / "a.txt", tmp_path / "sub" / "b.txt"
    dst.parent.mkdir()
    src.write_text("the new one")
    dst.write_text("the one it replaced")
    op = service.move(str(src), str(dst), overwrite=True)
    assert op.ok and dst.read_text() == "the new one" and not src.exists()
    assert op.data.get("replaced_backup")
    undo_journal.note_tool_result("file_move", results.ok("moved", op.data, verified=True))

    r = undo_journal.undo_last()
    assert r["ok"] and not r["skipped"]
    assert src.read_text() == "the new one"           # the moved file is back
    assert dst.read_text() == "the one it replaced"   # and what it replaced too


def test_an_overwriting_copy_is_undone(tmp_path):
    src, dst = tmp_path / "a.txt", tmp_path / "b.txt"
    src.write_text("copy me")
    dst.write_text("keep me")
    op = service.copy(str(src), str(dst), overwrite=True)
    assert op.ok and dst.read_text() == "copy me"
    undo_journal.note_tool_result("file_copy", results.ok("copied", op.data, verified=True))
    r = undo_journal.undo_last()
    assert r["ok"] and dst.read_text() == "keep me" and src.read_text() == "copy me"


def test_overwriting_a_folder_is_refused(tmp_path):
    src = tmp_path / "x"
    src.write_text("file")
    (tmp_path / "d" / "x").mkdir(parents=True)
    op = service.move(str(src), str(tmp_path / "d"), overwrite=True)   # lands on d\x, a folder
    assert not op.ok and op.error_type == "overwrite_directory_refused" and src.exists()


def test_the_backup_path_is_not_shown_to_the_model(monkeypatch, tmp_path):
    monkeypatch.setattr(safety, "evaluate", lambda *a, **k: {
        "allow": True, "risk": "medium", "requires_confirmation": False, "reason": "x"})
    monkeypatch.setattr(registry, "dispatch", lambda n, a: results.ok(
        "moved", {"src": "a", "dst": "b", "replaced": "b", "replaced_backup": "c"}, verified=True))
    r = executor.run_tool("file_move", {"src": "a", "dst": "b", "overwrite": True})
    assert "replaced_backup" in r.private_keys


# ---------------------------------------------------------------- 2. bulk counter
def test_file_move_many_counts_toward_the_per_task_pause(monkeypatch):
    monkeypatch.setattr(executor, "_MOVES_BY_TASK", {})
    monkeypatch.setattr(executor, "_BULK_APPROVED", set())
    monkeypatch.setattr(safety, "evaluate", lambda *a, **k: {
        "allow": True, "risk": "low", "requires_confirmation": False, "reason": "low_risk"})
    dispatched = []

    def dispatch(name, args):
        dispatched.append(len(args["moves"]))
        moves = [[m["src"], m["dst"]] for m in args["moves"]]
        return results.ok("moved", {"moves": moves, "moved": len(moves)}, verified=True)

    monkeypatch.setattr(registry, "dispatch", dispatch)

    def batch(i):
        moves = [{"src": f"C:/x/{i}_{n}.jpg", "dst": f"C:/x/p/{i}_{n}.jpg"} for n in range(10)]
        return executor.run_tool("file_move_many", {"moves": moves}, task_id="t", step_id=f"b{i}")

    assert batch(1).success
    second = batch(2)
    assert second.needs_confirmation, "30 files in three calls must not move without a question"
    assert dispatched == [10]
    assert batch(3).needs_confirmation


# ---------------------------------------------------------------- 3. canonical paths
@pytest.mark.skipif(sys.platform != "win32", reason="Windows path forms")
@pytest.mark.parametrize("spelling", [
    r"C:\Users\..\Windows\Fonts\x.ttf",
    r"\\localhost\C$\Windows\x.dll",
    r"\\127.0.0.1\c$\Windows\System32\x.dll",
    r"\\?\C:\Windows\x.dll",
    r"\\?\UNC\localhost\C$\Program Files\x.dll",
])
def test_other_spellings_of_a_system_path_are_still_system(spelling):
    assert safety.is_system_path(spelling)
    assert safety.is_forbidden_path(spelling)
    assert safety.is_read_blocked(spelling)


@pytest.mark.skipif(sys.platform != "win32", reason="8.3 names are Windows")
def test_a_short_name_is_expanded_before_checking():
    import ctypes

    long_dir = os.environ.get("ProgramFiles", r"C:\Program Files")
    buf = ctypes.create_unicode_buffer(1024)
    n = ctypes.windll.kernel32.GetShortPathNameW(long_dir, buf, 1024)
    if not n or buf.value.lower() == long_dir.lower():
        pytest.skip("this volume does not generate 8.3 names")
    short = buf.value + r"\x.dll"
    assert "~" in short
    assert safety.is_forbidden_path(short) and safety.is_read_blocked(short)


@pytest.mark.skipif(sys.platform != "win32", reason="drive roots")
def test_the_drive_root_is_read_blocked_however_it_is_written():
    assert safety.is_read_blocked("C:\\.")
    assert safety.is_read_blocked("C:\\")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows path forms")
def test_run_python_screens_the_canonical_path():
    for code in ("open(r'C:\\Users\\..\\Windows\\x.dll', 'w')",
                 "import shutil; shutil.rmtree(r'\\\\localhost\\C$\\Windows\\Temp')"):
        v = safety.evaluate("run_python", {"code": code})
        assert not v["allow"], code


def test_a_remote_admin_share_is_not_mistaken_for_a_local_folder(tmp_path):
    # Mapping \\otherhost\D$ to D:\ would let a network path pass a workspace check.
    c = safety.canonicalize(r"\\fileserver\D$\share\a.txt")
    assert c is not None and "fileserver" in str(c).lower()


# ---------------------------------------------------------------- 4. ancestors
def test_moving_or_recycling_the_folders_above_protected_data_is_refused():
    above = [paths.PROJECT_ROOT, paths.DATA_ROOT, paths.PROJECT_ROOT.parent]
    roots = [str(paths.PROJECT_ROOT.parent.parent)]
    for folder in above:
        f = str(folder)
        for tool, args in (("file_move_to_recycle_bin", {"path": f}),
                           ("file_rename", {"path": f, "new_name": "x"}),
                           ("file_move", {"src": f, "dst": f + "_moved"}),
                           ("file_move_many", {"moves": [{"src": f, "dst": f + "_m"}]})):
            v = safety.evaluate(tool, args, allowed_roots=roots)
            assert not v["allow"], (tool, f)


def test_a_file_beside_the_project_is_still_movable(tmp_path):
    assert not safety.is_protected_ancestor(str(tmp_path / "a.txt"))
    v = safety.evaluate("file_move", {"src": str(tmp_path / "a.txt"), "dst": str(tmp_path / "b.txt")},
                        allowed_roots=[str(tmp_path)])
    assert v["allow"]


def test_the_fernet_key_folder_is_protected():
    key_dir = paths.DATA_ROOT / "secrets_keys"
    assert safety.is_forbidden_path(str(key_dir / "fernet.key"))
    assert safety.is_forbidden_path(str(key_dir / "anything.txt"))
    assert safety.is_read_blocked(str(key_dir / "anything.txt"))


def test_the_service_itself_refuses_to_take_protected_data_away(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a protected folder reached the disk operation")

    monkeypatch.setattr(service.shutil, "move", boom)
    monkeypatch.setattr(service, "_shell_recycle", boom)
    for op in (service.move(str(paths.DATA_ROOT), str(paths.DATA_ROOT) + "_x"),
               service.move_to_recycle_bin(str(paths.PROJECT_ROOT)),
               service.rename(str(paths.DATA_ROOT), "elsewhere")):
        assert not op.ok and op.error_type in ("protected_path", "recycle_unsupported")


# ---------------------------------------------------------------- 10. open path
def test_opening_a_file_is_decided_by_what_it_is(tmp_path):
    cases = {"x.hta": "refuse", "x.py": "refuse", "x.cpl": "refuse", "x.url": "refuse",
             "x.appref-ms": "refuse", "x.settingcontent-ms": "refuse", "x.docm": "refuse",
             "x.iso": "refuse", "report.pdf.exe": "refuse", "x.lnk": "refuse",
             "x.pdf": "open", "photo.JPG": "open", "example.com.pdf": "open",
             "x.xyz": "confirm", "noext": "confirm"}
    for name, want in cases.items():
        (tmp_path / name).write_bytes(b"x")
        assert safety.open_path_policy(str(tmp_path / name)) == want, name
    assert safety.open_path_policy(str(tmp_path)) == "open"

    assert not safety.evaluate("desktop_open_path", {"path": str(tmp_path / "x.hta")})["allow"]
    unknown = safety.evaluate("desktop_open_path", {"path": str(tmp_path / "x.xyz")})
    assert unknown["allow"] and unknown["requires_confirmation"]
    assert not safety.evaluate("desktop_open_path", {"path": str(tmp_path / "x.pdf")})["requires_confirmation"]


def test_the_open_handler_refuses_programs_whoever_calls_it(monkeypatch, tmp_path):
    from app.tools import desktop as desktop_tools

    called = []
    monkeypatch.setattr(desktop_tools.service, "execute", lambda *a, **k: called.append(a) or {})
    for name in ("x.hta", "x.pyw", "x.msc", "x.vbe", "x.chm"):
        (tmp_path / name).write_bytes(b"x")
        r = desktop_tools._open_path({"path": str(tmp_path / name)})
        assert not r.success and r.error_type == "executable_open_blocked", name
    assert called == []


# ---------------------------------------------------------------- 11. zip
def test_zipping_a_folder_leaves_keys_and_env_files_out(monkeypatch, tmp_path):
    from app.files import workspace_policy
    from app.tools import file_work

    monkeypatch.setattr(workspace_policy, "can_write", lambda p: True)
    folder = tmp_path / "project"
    (folder / ".ssh").mkdir(parents=True)
    (folder / ".ssh" / "id_rsa").write_text("PRIVATE KEY")
    (folder / "prod.env").write_text("TOKEN=1")
    (folder / "server.key").write_text("k")
    (folder / "notes.txt").write_text("fine")
    r = file_work._zip({"paths": [str(folder)]})
    assert r.success and r.data["count"] == 1
    with zipfile.ZipFile(r.data["local_path"]) as z:
        assert z.namelist() == ["project/notes.txt"]
    assert len(r.data["left_out"]) == 3 and "沒有放進去" in r.summary


# ---------------------------------------------------------------- 15. undo conflict
def test_undo_never_overwrites_a_later_edit(tmp_path):
    doc = tmp_path / "報價單.txt"
    doc.write_text("v1 - the user's original")
    backup = undo_journal.backup_file(doc)
    doc.write_text("v2 - 小言's edit")
    undo_journal.record("edit_document", backups=[(doc, backup)], summary="修改")
    doc.write_text("v3 - the user edited it again afterwards")

    r = undo_journal.undo_last()
    assert doc.read_text() == "v3 - the user edited it again afterwards"
    assert r["restored"] == 0 and r["skipped"] and r["skipped"][0]["conflict"]
    beside = Path(r["skipped"][0]["restored_as"])
    assert beside.parent == tmp_path and beside.read_text() == "v1 - the user's original"


def test_undo_still_restores_an_untouched_edit(tmp_path):
    doc = tmp_path / "a.txt"
    doc.write_text("before")
    backup = undo_journal.backup_file(doc)
    doc.write_text("after")
    undo_journal.record("edit_document", backups=[(doc, backup)])
    r = undo_journal.undo_last()
    assert r["restored"] == 1 and not r["skipped"] and doc.read_text() == "before"


# ---------------------------------------------------------------- 16. no recycle bin
@pytest.mark.skipif(sys.platform != "win32", reason="Windows Recycle Bin")
def test_a_drive_without_a_recycle_bin_is_refused_honestly(monkeypatch, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x")
    called = []
    monkeypatch.setattr(service, "_shell_recycle", lambda p: called.append(p))
    monkeypatch.setattr(service, "_drive_type", lambda p: 2)   # removable
    op = service.move_to_recycle_bin(str(f))
    assert not op.ok and op.error_type == "no_recycle_bin" and called == [] and f.exists()
    assert not service.has_recycle_bin(r"\\server\share\a.txt")
