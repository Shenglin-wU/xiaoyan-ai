"""「你能幫我做什麼？」 was answered with a sentence about drawing and translation.

It never mentioned that this thing operates the computer, which is the whole
product. The general question fell into the ROUTING answer — the one for 「這件事
你自己做還是上網找 AI」 — because ai_tool_router returned CHAT, and CHAT means
「no task recognised in this sentence」. A fall-through, read as a statement about
what 小言 is.

The honest catalogue already existed, split into what works, what is half-built and
what is not built. It was reachable only through GET /api/capabilities, so the one
place a person actually asks the question never used it.
"""

from __future__ import annotations

import pytest

from app.agent import capability_inquiry


@pytest.mark.parametrize("message", [
    "你能幫我做什麼？", "你可以做什麼", "你會做什麼", "你有哪些功能",
])
def test_the_general_question_answers_with_things_to_say(message):
    """Examples in the asker's own words (2026-10-22): feature names such as
    「Windows 桌面控制」 meant nothing to an ordinary person."""
    answer = capability_inquiry.answer(message)
    assert "打開 YouTube" in answer and "填報名表" in answer, "operating the computer is the product"
    assert "照片" in answer and "提醒" in answer
    assert "作曲" not in answer, "that is the answer to a different question"


def test_it_says_what_it_asks_first_and_that_it_never_pretends():
    answer = capability_inquiry.general_answer()
    assert "先問你" in answer and "不會假裝做完" in answer


def test_only_what_this_computer_can_do_is_offered(monkeypatch):
    # Each line is there only while one of its tools is exposed (2026-11-11: read from
    # the tool registry itself, not from a separate list of capabilities).
    monkeypatch.setattr(capability_inquiry, "_on_hand", lambda: {"web_search", "file_list"})
    answer = capability_inquiry.general_answer()
    assert "YouTube" not in answer and "剪影片" not in answer and "整理檔案" in answer


def test_no_engineering_words_in_the_answer():
    answer = capability_inquiry.general_answer()
    for jargon in ("Windows 桌面控制", "授權資料夾", "UIA", "API", "工作區", "artifact"):
        assert jargon not in answer


def test_the_routing_question_still_gets_the_routing_answer():
    answer = capability_inquiry.answer("幫我做一張圖，這個你自己做還是要上網找 AI？")
    assert "我自己就能做" in answer
    assert "還不行的" not in answer


def test_a_broken_registry_never_fails_a_question_about_yourself(monkeypatch):
    from app.tools import registry

    def boom():
        raise RuntimeError("no registry")

    monkeypatch.setattr(registry, "exposed_tool_names", boom)
    answer = capability_inquiry.general_answer()
    assert answer.startswith(capability_inquiry.OPENING) and "整理檔案" in answer


def test_the_titles_are_not_engineering_vocabulary():
    """Technical language belongs behind 「查看執行過程」, not in what 小言 calls itself."""
    from app.agent import capability_overview

    titles = " ".join(str(i.get("title") or "")
                      for i in (capability_overview.overview().get("stable") or []))
    for jargon in ("理解層", "模組", "介面層", "runtime", "pipeline"):
        assert jargon not in titles
