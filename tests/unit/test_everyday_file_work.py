"""Everyday requests that were answered with a question, a timeout or a promise.

「幫我找下載資料夾裡最大的五個檔案」 searched for a file named 「裡最大的五個」 for
76 seconds; 「幫我找這週全聯的特價」 opened the search and said it was about to.
The five file tools are checked here without touching a real folder.
"""
from __future__ import annotations

import zipfile

import pytest

from app.agent import local_file_intent, safety
from app.tools import file_work, registry


@pytest.mark.parametrize("text", ["幫我找下載資料夾裡最大的五個檔案", "找桌面上最新的照片",
                                  "下載資料夾前 5 大的檔案", "把文件資料夾的檔案依大小排序"])
def test_ranking_is_not_a_file_name(text):
    assert not local_file_intent.parse(text).matched, text


def test_a_named_file_is_still_found_by_name():
    parsed = local_file_intent.parse("幫我找桌面上的報價單")
    assert parsed.matched and "報價單" in parsed.query


def test_the_search_reply_says_what_already_happened():
    import inspect

    from app.agent import direct_local_tasks

    source = inspect.getsource(direct_local_tasks._search_web)
    assert "我現在幫您搜尋" not in source and "已經在瀏覽器打開" in source


def test_free_path_never_returns_an_existing_file(tmp_path):
    first = tmp_path / "a.zip"
    first.write_text("x")
    assert file_work.free_path(first).name == "a_1.zip"
    assert file_work.free_path(tmp_path / "new.zip").name == "new.zip"


@pytest.fixture()
def open_workspace(monkeypatch):
    from app.files import workspace_policy

    for name in ("can_read", "can_write", "can_organize"):
        monkeypatch.setattr(workspace_policy, name, lambda path: True)


def test_an_archive_that_escapes_its_folder_is_refused(tmp_path, open_workspace):
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../../outside.txt", "no")
    r = file_work._unzip({"path": str(evil)})
    assert not r.success and r.error_type == "unsafe_archive"
    assert not (tmp_path.parent / "outside.txt").exists()


def test_a_chinese_name_from_a_windows_zip_is_readable(tmp_path, open_workspace):
    archive = tmp_path / "photos.zip"
    # Python always writes non-ASCII names as flagged UTF-8, so the Windows shape -
    # code-page bytes, no flag - is made by swapping a same-length placeholder.
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("XXXX.txt", "hi")
    archive.write_bytes(archive.read_bytes().replace(b"XXXX.txt", "照片".encode("cp950") + b".txt"))
    r = file_work._unzip({"path": str(archive)})
    assert r.success and r.verified
    assert (tmp_path / "photos" / "照片.txt").read_text() == "hi"


def test_the_tools_are_registered_with_the_right_risk():
    registry.ensure_loaded()
    for name in ("file_zip", "file_unzip", "pdf_merge", "image_edit"):
        assert registry.get(name).risk_level == "low", name
        assert safety._TOOL_ACTION.get(name) == "create", name
    assert registry.get("file_organize_by_date").risk_level == "medium"
    verdict = safety.evaluate("file_organize_by_date", {"folder": "C:/x"}, declared_risk="medium")
    assert verdict["requires_confirmation"]


def test_a_sentence_about_this_computer_never_opens_a_web_search():
    """With the name search standing down, 「找下載資料夾裡最大的五個檔案」 fell through
    to the web route and opened Google."""
    from app.agent import direct_local_tasks

    assert direct_local_tasks._search_web("幫我找下載資料夾裡最大的五個檔案") is None
    assert direct_local_tasks._search_web("幫我找桌面上最新的照片") is None


@pytest.mark.parametrize("text", ["把圖片資料夾裡最新的一張照片變成黑白", "把這張照片轉正",
                                  "把照片縮小一點", "幫我把這張圖旋轉90度"])
def test_changing_a_photo_is_an_edit_not_a_drawing(text):
    from app.agent import image_assets

    assert image_assets.wants_image_edit(text), text
