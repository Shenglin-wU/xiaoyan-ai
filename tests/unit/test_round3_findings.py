"""What live round 3 found: a condition read as a listing, a file name stored as a
memory, a correct save doubted into a delete request, and Windows' folder protection
reported as 「file not found」."""
from __future__ import annotations

from pathlib import Path

from app.agent import user_memory
from app.agent.skills import file_browse
from app.files import service


def test_a_condition_goes_to_the_model_not_the_listing():
    assert not file_browse._eligible("幫我找下載資料夾裡最大的檔案，如果超過 100MB 就告訴我它是什麼、多大")
    assert file_browse._eligible("幫我找下載資料夾裡最大的五個檔案")


def test_saving_a_file_is_not_remembering_it():
    facts = user_memory.extract("打開記事本，寫「學習測試」，幫我存起來，檔名 xiaoyan-learn.txt")["facts"]
    assert facts == []
    assert user_memory.extract("記住：以後幫我存檔都存到文件資料夾")["facts"], "a real 記住 still counts"


def test_windows_folder_protection_is_named(tmp_path):
    target = tmp_path / "blocked.txt"
    assert service._blocked_by_windows(FileNotFoundError(2, "x"), target)
    assert service._blocked_by_windows(PermissionError(13, "x"), target)
    assert not service._blocked_by_windows(FileNotFoundError(2, "x"), tmp_path / "nope" / "a.txt")
    msg = service._explain_write_error(PermissionError(13, "x"), target)
    assert "受控資料夾存取" in msg and "沒有存進去" in msg


def test_save_as_reports_what_the_file_holds():
    import inspect

    from app.tools import desktop_save

    assert "content_preview" in inspect.getsource(desktop_save._save_as)


def test_a_spreadsheet_saves_where_asked_with_numbers(tmp_path, monkeypatch):
    from openpyxl import load_workbook

    from app.files import workspace_policy
    from app.tools import office

    monkeypatch.setattr(workspace_policy, "can_write", lambda path: str(path).startswith(str(tmp_path)))
    target = tmp_path / "成績.xlsx"
    r = office._create_spreadsheet({"headers": ["姓名", "分數"], "rows": [["王小明", "90"], ["李小華", "85.5"]],
                                    "path": str(target)})
    assert r.success, (r.error_type, r.error_message)
    assert Path(r.data["local_path"]) == target
    rows = list(load_workbook(target).active.iter_rows(values_only=True))
    assert rows[1] == ("王小明", 90) and rows[2] == ("李小華", 85.5)
    again = office._create_spreadsheet({"headers": ["a"], "rows": [["1"]], "path": str(target)})
    assert Path(again.data["local_path"]) != target, "never overwrite"
    refused = office._create_spreadsheet({"headers": ["a"], "rows": [["1"]], "path": "C:/Windows/x.xlsx"})
    assert not refused.success and refused.error_type == "path_not_in_authorized_workspace"


def test_the_model_is_told_what_was_already_remembered():
    """It wrote preference_memory.txt into Documents to 「remember」 what memory had kept."""
    from app.agent import router

    note = router._memory_kept_note({"stored": [{"value": "以後存檔都存到文件資料夾"}]})
    assert "以後存檔都存到文件資料夾" in note and "不要另外寫檔案" in note
    assert router._memory_kept_note({"stored": []}) == ""
    assert router._memory_kept_note(None) == ""


def test_only_remembering_needs_no_model():
    assert user_memory.is_pure_remember("記住：以後幫我存檔都存到文件資料夾，不要存在桌面")
    assert user_memory.is_pure_remember("幫我記住我不吃香菜")
    assert not user_memory.is_pure_remember("記住我住楊梅，然後幫我查明天天氣")
    assert not user_memory.is_pure_remember("你記得我住哪裡嗎？")
    assert not user_memory.is_pure_remember("幫我存起來，檔名 a.txt")
    assert not user_memory.is_pure_remember("今天天氣如何")


def test_a_remember_turn_is_answered_locally():
    import uuid

    from app.agent import router
    from app.db import database

    tag = uuid.uuid4().hex[:6]
    env = router._remember_only(f"記住：我的車位是 B2-{tag}", f"mem-{tag}")
    assert env is not None and env["meta"]["reason"] == "memory_stored"
    assert "記住了" in env["friendly_message"] and tag in env["friendly_message"]
    for m in database.list_user_memories():
        if tag in str(m.get("value")):
            database.delete_user_memory(m["id"])
    assert router._remember_only("記住我住楊梅，然後幫我查天氣", "mem-x") is None
