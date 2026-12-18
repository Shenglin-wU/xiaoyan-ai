"""「把這份改成正式一點」 with a document open: the turn is told what is in front."""
from __future__ import annotations

from app.agent import foreground_context as fc

WORD = {"title": "報價單.docx - Word", "process_name": "WINWORD.EXE", "class_name": "OpusApp",
        "window_handle": "11", "bounds": {"left": 0, "top": 0, "right": 900, "bottom": 700}}
ORB = {"title": "tk", "process_name": "pythonw.exe", "class_name": "TkTopLevel",
       "window_handle": "12", "bounds": {"left": 10, "top": 10, "right": 360, "bottom": 530}}
WEB_UI = {"title": "小言 AI - Google Chrome", "process_name": "chrome.exe",
          "class_name": "Chrome_WidgetWin_1", "window_handle": "13",
          "bounds": {"left": 0, "top": 0, "right": 900, "bottom": 700}}
MINIMISED = {"title": "郵件", "process_name": "outlook.exe", "class_name": "rctrl_renwnd32",
             "window_handle": "14", "bounds": {"left": -32000, "top": -32000,
                                               "right": -31840, "bottom": -31970}}


def test_only_a_sentence_that_points_here_reads_the_screen():
    assert fc.points_here("把這份改成正式一點")
    assert fc.points_here("它在講什麼")
    assert fc.points_here("幫我摘要畫面上的內容")
    assert not fc.points_here("剛剛那個再做一次")
    assert not fc.points_here("其它的也一起")
    assert not fc.points_here("今天天氣如何")
    assert not fc.points_here(r"把這份 C:\Users\me\a.docx 改短")
    assert not fc.points_here("這個是什麼\n\n（我圈選了以下畫面，請你用工具讀取這張圖片來回答：")


def test_小言s_own_windows_and_minimised_ones_are_skipped():
    assert fc.front_window([ORB, WEB_UI, MINIMISED, WORD]) is WORD


def test_the_note_names_the_app_and_the_open_file():
    note = fc.describe([ORB, WORD], usable=lambda w: True, details=lambda w: {"file": r"C:\Users\me\報價單.docx"})
    assert "Word" in note and "報價單.docx - Word" in note
    assert r"C:\Users\me\報價單.docx" in note


def test_explorer_selection_is_listed():
    explorer = dict(WORD, title="下載", process_name="explorer.exe", class_name="CabinetWClass")
    note = fc.describe([explorer], details=lambda w: {"folder": r"C:\Users\me\Downloads",
                                                      "selected": [r"C:\Users\me\Downloads\a.pdf"]})
    assert "檔案總管" in note and r"Downloads\a.pdf" in note


def test_sensitive_windows_say_nothing():
    bank = dict(WORD, title="網路銀行 - 登入", process_name="chrome.exe")
    assert fc.describe([bank], details=lambda w: {}) == ""


def test_nothing_in_front_says_nothing():
    assert fc.describe([ORB, MINIMISED], details=lambda w: {}) == ""


def test_the_active_window_wins_unless_it_is_小言():
    popup = dict(WORD, title="聊天", process_name="chrome.exe")
    assert fc.front_window([popup, WORD], foreground=WORD) is WORD
    assert fc.front_window([popup, WORD], foreground=ORB) is popup


def test_windows_nobody_can_see_are_passed_over():
    popup = dict(WORD, title="聊天", process_name="chrome.exe", window_handle="99")
    assert fc.front_window([popup, WORD], usable=lambda w: w["window_handle"] != "99") is WORD
