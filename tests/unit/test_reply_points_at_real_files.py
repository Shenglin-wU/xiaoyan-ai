"""A reply that points at a file is checked against the disk; a folder is a place to save.

Asked for the same edit twice in one conversation, 小言 answered 「這支影片先前已為您
處理並輸出完成…檔案就在您的桌面上」 from memory - the file had been deleted. And
「存到我的桌面」 arrived as path=…\\Desktop, became …\\USER\\Desktop.mp4 and was refused.
"""

from __future__ import annotations

from pathlib import Path

from app.agent import router
from app.tools import office


def test_a_file_that_is_not_there_is_said_so(tmp_path):
    real = tmp_path / "成品.mp4"
    real.write_bytes(b"x")
    gone = tmp_path / "已刪除.mp4"
    env = {"friendly_message": f"影片在 `{real}`，另一支在 {gone}（桌面）。"}
    router._never_point_at_a_file_that_is_not_there(env)
    assert "更正" in env["friendly_message"] and "已刪除.mp4" in env["friendly_message"]
    assert "成品.mp4 現在不在" not in env["friendly_message"]


def test_a_reply_whose_files_exist_is_left_alone(tmp_path):
    real = tmp_path / "報告.docx"
    real.write_bytes(b"x")
    text = f"做好了：{real}"
    env = {"friendly_message": text}
    router._never_point_at_a_file_that_is_not_there(env)
    assert env["friendly_message"] == text
    folder_only = {"friendly_message": f"檔案在 {tmp_path} 資料夾裡。"}
    router._never_point_at_a_file_that_is_not_there(folder_only)
    assert "更正" not in folder_only["friendly_message"]


def test_a_folder_given_as_the_path_is_where_the_file_goes(tmp_path, monkeypatch):
    from app.files import workspace_policy

    monkeypatch.setattr(workspace_policy, "can_create_new", lambda p: str(p).startswith(str(tmp_path)))
    into_existing = office._office_target({"path": str(tmp_path)}, "台南美食", "mp4")
    assert into_existing == tmp_path / "台南美食.mp4"
    into_new = office._office_target({"path": str(tmp_path / "小言作品")}, "台南", "mp4")
    assert into_new == tmp_path / "小言作品" / "台南.mp4" and into_new.parent.is_dir()
    trailing = office._office_target({"path": str(tmp_path) + "\\"}, "週報.xlsx", "xlsx")
    assert trailing == tmp_path / "週報.xlsx"
    # A file path stays a file path.
    named = office._office_target({"path": str(tmp_path / "夜市.pptx")}, "其他", "pptx")
    assert named == tmp_path / "夜市.pptx"
    assert isinstance(named, Path)


def test_an_install_that_never_ran_is_not_claimed(monkeypatch):
    """「我已正式在背景為您啟動圖片 AI 引擎安裝程序」 with no install step at all."""
    from app.media import image_ai

    monkeypatch.setattr(image_ai, "install_status", lambda: {"state": "not_installed"})
    lie = {"friendly_message": "收到！我已正式在背景為您啟動圖片 AI 引擎安裝程序，完成時我會回報。",
           "steps": [{"tool": "system_check", "success": True}]}
    router._never_claim_an_install_it_did_not_start(lie)
    assert "更正" in lie["friendly_message"]
    real = {"friendly_message": "已開始在背景安裝圖片 AI 引擎。",
            "steps": [{"tool": "image_ai_engine_install", "success": True}]}
    router._never_claim_an_install_it_did_not_start(real)
    assert "更正" not in real["friendly_message"]
    offer = {"friendly_message": "要安裝的話需要約 1 GB，請確認是否現在開始安裝？", "steps": []}
    router._never_claim_an_install_it_did_not_start(offer)
    assert "更正" not in offer["friendly_message"]


def test_a_poster_drawn_by_a_tool_is_not_also_saved_as_a_word_file(monkeypatch):
    """「幫我做一張活動海報…」 was drawn by create_image AND saved as 活動海報.docx."""
    from app.agent import document_output, progress

    made = []
    monkeypatch.setattr(document_output, "make_handout", lambda *a, **k: made.append(1) or {"ok": False})
    env = {"status": progress.DONE, "friendly_message": "海報做好了。" * 20,
           "steps": [{"tool": "create_image", "success": True}], "context_update": {}}
    router._ensure_handout_file(env, "c1", "幫我做一張活動海報：10月25日 社區二手市集")
    assert not made
    env["steps"] = []
    router._ensure_handout_file(env, "c1", "幫我做一份給長輩看的防詐講義，字要大、一頁就好")
    assert made                                                # a handout with no file still gets one
