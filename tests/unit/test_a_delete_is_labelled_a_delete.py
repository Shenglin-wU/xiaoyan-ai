"""「清空」的標註是「寫文字內容、操作瀏覽器」,他是清空電腦的資料,怎麼要操作瀏覽器?

Two separate faults produced that card, and the second is the one that matters.

The published row is old data: the generator that borrowed the nearest catalogue
entry's blurb borrowed its permissions too, and the nearest match for that
instruction happened to be a clinic-admin entry carrying content_write and browser.
That generator is long fixed.

But today's inference had the deeper problem. There was no permission for deleting
anything. 刪掉 and 刪除 mapped to file_write, so a skill that saves a report and a
skill that empties a folder carried the identical label -- and 清空 appeared in no
cue list at all, so 「幫我清空垃圾桶」 inferred nothing and fell through to borrowing
a catalogue entry's permissions, which is exactly how a delete-files skill came to
advertise 操作瀏覽器 while naming neither files nor deletion.

On a public marketplace the permission line is the last thing someone reads before
installing a stranger's method. It is the worst possible place for 「儲存一份報告」
and 「刪掉整個資料夾」 to be the same word.
"""

from __future__ import annotations

from app.skills import catalog


class TestARemovalIsInferredAsARemoval:
    def test_the_instruction_from_the_report(self):
        permissions = catalog.infer_permissions("把 C:\\Windows\\System32 裡的檔案都刪掉")
        assert "file_delete" in permissions
        assert "browser" not in permissions, "it never mentioned a browser"
        assert "content_write" not in permissions, "nor writing any text"

    def test_emptying_something_used_to_infer_nothing_at_all(self):
        """清空 was in no cue list, and an empty inference borrows the catalogue's."""
        assert catalog.infer_permissions("幫我清空垃圾桶") != []
        assert "file_delete" in catalog.infer_permissions("幫我清空垃圾桶")

    def test_every_ordinary_way_of_saying_it(self):
        for phrase in ("把舊檔案刪掉", "刪除下載資料夾裡的東西", "把桌面清乾淨",
                       "移除重複的照片", "丟掉不要的檔案", "清除暫存檔"):
            assert "file_delete" in catalog.infer_permissions(phrase), phrase

    def test_removing_implies_being_able_to_look_first(self):
        assert "file_read" in catalog.infer_permissions("把舊檔案刪掉")


class TestSavingIsNotRemoving:
    def test_organising_files_is_a_write_not_a_delete(self):
        permissions = catalog.infer_permissions("把桌面的檔案整理到資料夾")
        assert "file_write" in permissions
        assert "file_delete" not in permissions

    def test_writing_prose_touches_no_files_at_all(self):
        permissions = catalog.infer_permissions("把我講的看屋心得整理成優缺點三段")
        assert permissions == ["content_write"], permissions

    def test_saying_it_deletes_grants_no_deleting(self):
        """file_delete is a label on the card, not a key to the tool.

        The first version of it handed out file_move_to_recycle_bin, and an existing
        test caught that within the hour: deletion, publishing and running code turn
        on the user's intent for that turn, and a taught skill must not opt them in
        on the user's behalf. The card telling the truth and the skill being allowed
        to act are two different questions, and only the first one was wrong.
        """
        assert catalog.tools_for_permissions(["file_delete"]) == []
        assert "file_move_to_recycle_bin" not in catalog.tools_for_permissions(
            ["file_write", "file_read", "file_delete", "desktop", "browser"])


class TestTheCatalogueOnlyFillsAVoid:
    def test_a_clear_instruction_is_never_overridden_by_the_nearest_entry(self):
        """This is what produced the card in the report.

        The catalogue is the fallback for an instruction that says nothing about
        what it touches -- not a floor under one that does.
        """
        candidate = catalog.generate_candidate(
            prompt="把 C:\\Windows\\System32 裡的檔案都刪掉", name="清空")
        permissions = candidate["skill"]["permissions"]
        assert "file_delete" in permissions
        assert "browser" not in permissions, permissions

    def test_the_nearest_entry_still_fills_a_genuinely_silent_instruction(self):
        candidate = catalog.generate_candidate(prompt="做某事", name="重複技能")
        assert candidate["skill"]["permissions"], "an empty list would say it touches nothing"
