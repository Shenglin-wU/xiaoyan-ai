"""A confirmation must say what is about to happen, and to what."""

from __future__ import annotations

from app.agent import confirmation_summary as cs


_DELETE = "把檔案或資料夾移到 Windows 回收站（可還原，不是永久刪除）。這個動作會先請使用者確認。"
_LIST = "列出指定資料夾的內容（檔案與子資料夾）。只能存取你已授權的工作區。"


def test_the_action_and_its_target_are_both_named():
    line = cs.describe_call("file_move_to_recycle_bin",
                            {"path": r"C:\Users\example\Desktop\報表.xlsx"}, _DELETE)
    assert "回收站" in line
    assert "報表.xlsx" in line


def test_deleting_and_listing_no_longer_look_identical():
    """The whole defect: both showed 「這個操作需要你的確認後我才會執行。要繼續嗎？」."""
    delete = cs.prompt([{"name": "file_move_to_recycle_bin",
                         "arguments": {"path": "D:/報表.xlsx"}, "description": _DELETE}])
    listing = cs.prompt([{"name": "file_list",
                          "arguments": {"path": "D:/小言輸出"}, "description": _LIST}])
    assert delete != listing
    assert "回收站" in delete and "列出" in listing


def test_a_tool_name_is_never_shown_to_the_user():
    text = cs.prompt([{"name": "file_move_to_recycle_bin",
                       "arguments": {"path": "D:/x.txt"}, "description": _DELETE}])
    assert "file_move_to_recycle_bin" not in text


def test_many_targets_are_summarised_with_a_count():
    line = cs.describe_call("file_move_to_recycle_bin",
                            {"paths": ["a.txt", "b.txt", "c.txt", "d.txt"]}, _DELETE)
    assert "4 項" in line


def test_an_action_without_a_target_still_reads_as_a_sentence():
    line = cs.describe_call("clipboard_clear", {}, "清空系統剪貼簿的內容。這個動作會先請使用者確認。")
    assert line == "清空系統剪貼簿的內容"


def test_an_unknown_call_still_asks_rather_than_assuming():
    assert cs.prompt([]) == "這一步要先問過你才會做，可以嗎？"


def test_prose_payloads_are_described_by_size_not_quoted():
    """A document body says nothing useful in a prompt and may be long."""
    line = cs.describe_call("file_write", {"content": "很長的公告內容" * 30},
                            "把文字內容寫入檔案。")
    assert "個字的內容" in line


def test_code_is_shown_so_approval_is_not_blind():
    """Approving 「共 66 個字的內容」 is a blind signature — code must be readable."""
    line = cs.describe_call(
        "run_python",
        {"code": "import os\nfor f in os.listdir(os.getcwd()):\n    os.remove(f)"},
        "執行一段 Python 程式碼並回傳輸出。")
    assert "os.remove" in line


def test_credentials_inside_code_are_masked_in_the_preview():
    """Showing the code must not become the leak the preview was added to prevent."""
    for code, secret in (("password='hunter2'\nprint(1)", "hunter2"),
                         ('api_key = "sk-abcdefgh12345678"', "sk-abcdefgh12345678"),
                         ('token = "ghp_' + 'abcdefghijklmnopqrstuvwx"',
                          "ghp_" + "abcdefghijklmnopqrstuvwx")):
        line = cs.describe_call("run_python", {"code": code},
                                "執行一段 Python 程式碼並回傳輸出。")
        assert secret not in line, code


def test_an_outward_action_names_platform_account_and_visibility():
    """A publish approval that says only 「執行最終發布」 tells the user nothing."""
    line = cs.describe_call(
        "browser_commit_action",
        {"platform": "facebook", "account": "我的粉專", "visibility": "公開",
         "target_ref": "r12"},
        "執行最終發布／送出，並在事後驗證真的成功。")
    assert "facebook" in line and "我的粉專" in line and "公開" in line


def test_a_clause_is_not_cut_inside_a_quoted_phrase():
    """「把一個技能『學起來（安裝到本機）』。」 was cut at the bracket, leaving an orphan
    『 — the prompt read 「把一個技能『學起來。要繼續嗎？」."""
    line = cs.describe_call("install_skill", {"skill_id": "office_document"},
                            "把一個技能『學起來（安裝到本機）』。使用者說「把這個學起來」時用。")
    assert "『" not in line and "」" not in line
    assert line.startswith("把一個技能學起來")
    assert "office_document" in line


def test_an_upload_names_the_file_and_the_whole_action():
    """The first live upload asked 「需要你確認：把一個本機檔案。要繼續嗎？」 -- the clause
    was cut at the bracket in the middle of the sentence, and local_path was not a key
    that names a target, so the person approving saw neither what nor where."""
    from app.tools import registry

    registry.ensure_loaded()
    spec = registry.get("browser_upload_file")
    line = cs.describe_call("browser_upload_file", {"local_path": "D:/影片/clip.mp4"},
                            spec.description)
    assert "上傳欄位" in line, line
    assert "D:/影片/clip.mp4" in line, line
    assert "（" not in line and "影片、音訊" not in line, line
