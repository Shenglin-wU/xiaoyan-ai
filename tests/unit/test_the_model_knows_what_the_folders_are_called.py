"""「在測試區建一個 memo.txt」 -> 「我沒有權限在電腦的資料夾裡建立或寫入檔案」.

That answer was false. file_write works, and the workspace in question permits
writing. The model simply had never been told that the folder the user calls
「測試區」 is a particular path: display_name is stored in the database and then
dropped everywhere downstream — the capability report carries path and
permission_level only, and the loop passes bare paths as allowed_roots.

A capability the product HAS, reported as absent, is the mirror of faking
success, and it is the shape that makes 小言 look less capable than it is.
"""

from __future__ import annotations

from app.agent import loop


FILE_TOOLS = [{"name": "file_write"}, {"name": "browser_click"}]


def _rows(monkeypatch, rows):
    from app.db import database
    monkeypatch.setattr(database, "list_workspaces", lambda: rows)


def test_the_folder_the_user_names_is_mapped_to_a_path(monkeypatch):
    _rows(monkeypatch, [{"display_name": "測試區", "path": r"C:\Users\example\Desktop\測試",
                         "permission_level": "organize"}])
    note = loop._workspace_note(FILE_TOOLS)
    assert "測試區" in note
    assert r"C:\Users\example\Desktop\測試" in note
    assert "可讀寫" in note


def test_read_only_workspaces_are_marked_as_such(monkeypatch):
    _rows(monkeypatch, [{"display_name": "參考資料", "path": r"D:\ref",
                         "permission_level": "read_only"}])
    note = loop._workspace_note(FILE_TOOLS)
    assert "唯讀" in note and "可讀寫" not in note


def test_nothing_is_said_when_no_file_tool_is_on_the_table(monkeypatch):
    _rows(monkeypatch, [{"display_name": "測試區", "path": r"C:\x", "permission_level": "output"}])
    assert loop._workspace_note([{"name": "browser_click"}]) == ""


def test_no_workspaces_means_no_claim_about_folders(monkeypatch):
    _rows(monkeypatch, [])
    assert loop._workspace_note(FILE_TOOLS) == ""


def test_a_broken_database_never_takes_the_turn_down(monkeypatch):
    from app.db import database

    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(database, "list_workspaces", boom)
    assert loop._workspace_note(FILE_TOOLS) == ""


def test_the_note_reaches_the_system_prompt(monkeypatch):
    """The mapping is useless unless the running loop actually sends it."""
    import inspect
    src = inspect.getsource(loop.run_tool_loop)
    # allowed_schemas: the note describes every folder the turn may use, including when
    # the file tools arrive a round later through request_tools.
    assert ("_workspace_note(allowed_schemas)" in src or "_workspace_note(schemas)" in src),         "built but not wired is the same as absent"
