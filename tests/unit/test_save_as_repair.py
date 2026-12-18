"""desktop_save_as after the visual live test dd9b748b (2026-12-03): the Save As box showed the
new name, Windows asked to replace the ORIGINAL file, the agent said No, and nothing was saved.
The tool now finds out what the dialog will really write, never answers Yes, cancels, says so,
and does not do the same save again; and a request limit is said as a limit.
Offline: every Windows call is a stand-in; no window, no key, no click."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

from app.tools import desktop_save

WINDOW = {"window_handle": "100", "title": "會議紀錄_原始.txt - 記事本", "process_id": 9, "class_name": "Notepad"}
UNTITLED = {**WINDOW, "title": "未命名 - 記事本"}
DIALOG = {"window_handle": "200", "title": "另存新檔", "process_id": 9, "class_name": "#32770"}
PROMPT = {"window_handle": "300", "title": "確認另存新檔", "process_id": 9, "class_name": "#32770"}
LABELS = {("300", 6): "是(&Y)", ("300", 7): "否(&N)", ("200", 2): "取消", ("200", 1): "存檔(&S)"}


class World:
    """A program window, its Save As dialog and what pressing OK does there."""

    def __init__(self, tmp_path: Path, monkeypatch, *, window=WINDOW, behaviour="saves", owner=("100", True)):
        self.folder = tmp_path / "test_files"
        self.folder.mkdir()
        self.original = self.folder / "會議紀錄_原始.txt"
        self.original.write_bytes("出席人數：5 人\r\n".encode("utf-8"))
        self.original_bytes = self.original.read_bytes()
        self.window, self.behaviour, self.owner = dict(window), behaviour, owner
        self.windows = [self.window]
        self.keys, self.pressed, self.filled, self.open = [], [], [], {"200": True, "300": True}
        self.clock = [1_000.0]
        self.labels = dict(LABELS)
        mp = monkeypatch
        mp.setattr(desktop_save.workspace_policy, "can_write", lambda p: True)
        from app.safety import browser_desktop_guard

        mp.setattr(browser_desktop_guard, "is_browser_or_unknown", lambda h: False)
        mp.setattr(desktop_save.service, "execute", self.execute)
        mp.setattr(desktop_save.windows_uia, "list_windows", lambda *a, **k: list(self.windows))
        mp.setattr(desktop_save.windows_uia, "window_owner",
                   lambda h: (self.owner[1], int(self.owner[0]) if self.owner[1] else 0))
        mp.setattr(desktop_save.windows_uia, "fill_file_dialog", self.fill)
        mp.setattr(desktop_save, "_press", self.press)
        mp.setattr(desktop_save, "_is_open", lambda h: self.open.get(str(h), False))
        mp.setattr(desktop_save, "_wait_closed", lambda h, seconds=3.0: not self.open.get(str(h), False))
        mp.setattr(desktop_save, "_texts", lambda h: ["確認另存新檔", "會議紀錄_原始.txt 已經存在。", "您要取代它嗎？",
                                                      "是(&Y)", "否(&N)"])
        mp.setattr(desktop_save.time, "time", lambda: self.clock[0])
        mp.setattr(desktop_save.time, "sleep", lambda s: self.clock.__setitem__(0, self.clock[0] + s))
        mp.setattr(desktop_save, "_FAILED", {})

    def execute(self, command, payload=None):
        if command == "press_key":
            self.keys.append(payload["key"])
            if DIALOG not in self.windows:
                self.windows.append(dict(DIALOG))
        return {"success": True, "window_handle": self.window["window_handle"]}

    def fill(self, handle, path, wait_s=4.0):
        self.filled.append((handle, path))
        if self.behaviour == "saves":                     # the dialog took the name
            Path(path).write_text("出席人數：7 人", encoding="utf-8")
            os.utime(path, (self.clock[0], self.clock[0]))
            self.windows.remove(DIALOG)
            return {"filled": True, "closed": True, "reason": ""}
        if self.behaviour == "keeps_the_original":        # box shows the name; Windows asks about the original
            self.windows.append(dict(PROMPT))
            return {"filled": True, "closed": False, "reason": "dialog_did_not_accept_the_file"}
        if self.behaviour == "also_touches_the_original":
            Path(path).write_text("x", encoding="utf-8")
            os.utime(path, (self.clock[0], self.clock[0]))
            self.original.write_bytes(b"changed")
            return {"filled": True, "closed": True, "reason": ""}
        if self.behaviour == "writes_an_old_file":
            Path(path).write_text("x", encoding="utf-8")
            os.utime(path, (self.clock[0] - 3600, self.clock[0] - 3600))
            return {"filled": True, "closed": True, "reason": ""}
        return {"filled": True, "closed": False, "reason": "dialog_did_not_accept_the_file"}   # nothing at all

    def press(self, handle, button_id, label_re):
        label = self.labels.get((str(handle), button_id), "")
        if not label or not label_re.search(label):
            return False
        self.pressed.append((str(handle), button_id))
        self.open[str(handle)] = False
        if str(handle) == "300" and PROMPT in self.windows:
            self.windows.remove(PROMPT)
        return True

    def save(self, name="會議紀錄_修改.txt"):
        return desktop_save._save_as({"path": str(self.folder / name), "window_handle": self.window["window_handle"]})


def _yes_never(w: World):
    assert all(bid != 6 for _h, bid in w.pressed)


def test_a_new_untitled_document_is_saved_and_checked(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, window=UNTITLED)
    r = w.save("小言測試紀錄.txt")
    assert r.success and r.verified and "other_files_in_folder_unchanged" in r.verification_evidence
    assert (w.folder / "小言測試紀錄.txt").exists() and w.original.read_bytes() == w.original_bytes
    assert w.keys == ["ctrl+shift+s"] and w.pressed == []


def test_an_opened_document_saved_as_a_separate_copy_leaves_the_original(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    r = w.save()
    assert r.success and r.data["other_files_in_folder_unchanged"]
    assert (w.folder / "會議紀錄_修改.txt").read_text(encoding="utf-8") == "出席人數：7 人"
    assert w.original.read_bytes() == w.original_bytes


def test_a_name_shown_but_not_taken_is_found_declined_cancelled_and_said(tmp_path, monkeypatch):
    """The live test: the box held the new path, Windows asked to replace the original."""
    w = World(tmp_path, monkeypatch, behaviour="keeps_the_original")
    r = w.save()
    assert not r.success and r.error_type == "save_target_was_another_file"
    assert w.pressed == [("300", 7), ("200", 2)]           # No on the question, then Cancel on Save As
    _yes_never(w)
    assert r.data["existing_file"] == "會議紀錄_原始.txt" and r.data["declined"] and r.data["save_dialog_cancelled"]
    assert r.data["do_not_retry_same_way"] and "不要重試" in r.error_message
    assert not (w.folder / "會議紀錄_修改.txt").exists() and w.original.read_bytes() == w.original_bytes


def test_the_same_save_into_the_same_document_is_not_done_again(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, behaviour="keeps_the_original")
    w.save()
    keys_before, filled_before = list(w.keys), list(w.filled)
    again = w.save()
    assert not again.success and again.data["repeated"] and again.error_type == "save_target_was_another_file"
    assert w.keys == keys_before and w.filled == filled_before        # nothing pressed, nothing filled
    w.clock[0] += desktop_save.FAILED_KEEP_S + 1                      # later, it may be tried again
    w.windows = [w.window]
    w.save()
    assert len(w.filled) == len(filled_before) + 1


def test_an_overwrite_question_without_a_recognisable_no_is_left_unanswered(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, behaviour="keeps_the_original")
    w.labels[("300", 7)] = "取代"                                     # not a No button: never guessed
    r = w.save()
    assert not r.success and not r.data["declined"] and w.pressed == []
    assert "沒有回答" in r.error_message and "不能按「是」" in r.error_message
    assert w.original.read_bytes() == w.original_bytes


@pytest.mark.parametrize("owner", [("999", True), ("0", False)])
def test_a_dialog_not_owned_by_this_window_is_not_touched(tmp_path, monkeypatch, owner):
    w = World(tmp_path, monkeypatch, owner=owner)
    r = w.save()
    assert not r.success and r.error_type == "save_dialog_not_of_this_window"
    assert w.filled == [] and w.pressed == []


def test_another_file_changing_during_the_save_is_never_a_clean_save(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, behaviour="also_touches_the_original")
    r = w.save()
    assert not r.success and r.error_type == "another_file_changed" and r.data["changed"] == ["會議紀錄_原始.txt"]


def test_no_file_means_no_save_and_the_dialog_is_cancelled(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, behaviour="nothing")
    r = w.save()
    assert not r.success and r.error_type == "save_not_confirmed" and r.data["dialog_cancelled"]
    assert w.pressed == [("200", 2)]
    _yes_never(w)


def test_an_old_file_at_the_path_is_not_this_save(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, behaviour="writes_an_old_file")
    r = w.save()
    assert not r.success and r.error_type == "output_not_new"


def test_an_existing_destination_is_refused_before_anything_is_pressed(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    r = w.save("會議紀錄_原始.txt")
    assert not r.success and r.error_type == "file_exists" and w.keys == []


def test_the_button_labels_are_read_as_written_on_windows():
    no, cancel = desktop_save._NO_LABEL, desktop_save._CANCEL_LABEL
    assert [bool(no.search(x)) for x in ("否(&N)", "&No", "No", "是(&Y)", "&Yes", "None")] == \
        [True, True, True, False, False, False]
    assert [bool(cancel.search(x)) for x in ("取消", "&Cancel", "確定")] == [True, True, False]
    assert desktop_save._EXISTS_RE.search("會議紀錄_原始.txt 已經存在。 您要取代它嗎？")[1] == "會議紀錄_原始.txt"


# ---- a request limit is said as a limit ------------------------------------------------------
class _Limit(RuntimeError):
    request_limit = True


def test_a_request_limit_is_a_limit_not_an_outage_and_offers_no_other_model():
    from app.agent import loop, router

    assert loop.request_limit_reached(_Limit("model call limit 20 reached"))
    try:
        try:
            raise _Limit("budget: spent …")
        except _Limit as inner:
            raise RuntimeError("wrapped") from inner
    except RuntimeError as outer:
        assert loop.request_limit_reached(outer)
    assert not loop.request_limit_reached(RuntimeError("connection refused"))
    out = router._run_loop_safely(lambda: (_ for _ in ()).throw(_Limit("model call limit 20 reached")), "c")
    assert out["meta"]["reason"] == "request_limit" and not router._is_provider_failure(out)
    for word in ("連不上", "openai", "OpenAI", "改用"):
        assert word not in out["friendly_message"]
    said = loop._kept_when_limit_reached([{"tool": "desktop_set_text", "success": True, "summary": "已設定文字內容。"}],
                                         _Limit("model call limit 20 reached"))
    assert "請求次數的上限" in said and "已設定文字內容" in said and "沒有換別的模型" in said


def test_the_test_runners_refusals_are_limits():
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("autonomous_notepad_live", root / "scripts" / "autonomous_notepad_live.py")
    live = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(live)
    from app.agent import loop

    assert loop.request_limit_reached(live.Refused("model call limit 20 reached"))
