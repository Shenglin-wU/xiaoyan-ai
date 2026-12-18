"""「幫我打開桌面的 Word」 listed 25 files with 「word」 in the name, and 「幫我打開 Word
這個程式，我要 key 資料」 searched the disk for the whole phrase. Both open Word."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agent import direct_local_tasks as d


@pytest.fixture
def opened(monkeypatch):
    calls = []

    def dispatch(name, args):
        calls.append((name, dict(args)))
        return SimpleNamespace(success=True, verified=True, summary="opened",
                               error_message="", error_type="")

    monkeypatch.setattr(d.registry, "dispatch", dispatch)
    return calls


@pytest.mark.parametrize("text", ["幫我打開桌面的 Word", "幫我打開 Word 這個程式，我要 key 資料",
                                  "打開 word", "幫我開啟Excel程式"])
def test_the_program_is_opened(opened, text):
    env = d.maybe_handle(text, "t")
    assert env and env["meta"]["reason"] == "direct_open_app"
    assert opened[0][0] == "desktop_open_app"


def test_a_second_task_after_the_program_goes_to_the_loop(opened):
    assert d._open_app("打開小算盤，幫我算 1234 乘以 5678") is None


def test_a_file_with_that_name_is_still_a_file():
    assert d._candidate_app("word.docx") == ""
    assert d._candidate_app("報價單") == ""


ITEMS = [{"name": "Adobe Illustrator CS6.lnk", "path": "C:/Users/u/Desktop/Adobe Illustrator CS6.lnk"},
         {"name": "Adobe Photoshop CS6 (64 Bit).lnk", "path": "C:/Users/u/Desktop/Adobe Photoshop CS6 (64 Bit).lnk"},
         {"name": "adobe_notes.txt", "path": "C:/Users/u/Desktop/x/adobe_notes.txt"}]


def test_adobe_software_finds_the_shortcuts_and_asks_which(opened, monkeypatch):
    """「幫我打開 Adobe 的軟體」 searched for the name 「Adobe 的軟體」 and found nothing."""
    monkeypatch.setattr(d, "_search_common_local_items", lambda q, **k: list(ITEMS))
    env = d._open_any_local_item("幫我打開 Adobe 的軟體", "t")
    text = env["friendly_message"]
    assert "Illustrator" in text and "Photoshop" in text and "adobe_notes" not in text


def test_one_matching_program_is_opened(opened, monkeypatch):
    monkeypatch.setattr(d, "_search_common_local_items", lambda q, **k: list(ITEMS))
    env = d._open_any_local_item("幫我打開 Photoshop 軟體", "t")
    assert env["meta"]["reason"] == "direct_open_any_local_item"
    assert opened[0] == ("desktop_open_path", {"path": ITEMS[1]["path"]})
