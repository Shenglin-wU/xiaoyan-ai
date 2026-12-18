r"""A whole place written into the NAME is where the file goes.

Free-key stability check (2026-11-03): 「…存到下載的小言作品資料夾」 came to video_edit as
name=C:\Users\…\Downloads\小言作品\薪和院精選短影音.mp4 with no path. The slashes became
underscores, the film was saved beside its photos as C_Users_USER_Downloads_…mp4, and the
reply said it was in 小言作品."""

from __future__ import annotations

from pathlib import Path

from app.tools import office


def test_a_full_path_in_the_name_becomes_the_place():
    where, name = office.path_in_name("", r"C:\Users\x\Downloads\小言作品\薪和院精選短影音.mp4")
    assert where == r"C:\Users\x\Downloads\小言作品\薪和院精選短影音.mp4"
    assert name == "薪和院精選短影音"


def test_a_plain_name_or_a_given_path_is_left_alone():
    assert office.path_in_name("", "薪和院精選短影音") == ("", "薪和院精選短影音")
    assert office.path_in_name(r"D:\片", r"C:\a\b.mp4") == (r"D:\片", r"C:\a\b.mp4")


def test_the_shared_save_rule_uses_it(tmp_path, monkeypatch):
    from app.files import workspace_policy

    monkeypatch.setattr(workspace_policy, "can_create_new", lambda p: True)
    want = tmp_path / "小言作品" / "夜市介紹.xlsx"
    want.parent.mkdir()
    got = office._office_target({}, str(want), "xlsx")
    assert got is not None and Path(got).parent == want.parent
    assert Path(got).name.startswith("夜市介紹")
