"""找一個線上工具,不是在找一個檔案。

Asked end to end through the dev router, with the real model:

    我有一支影片想轉成 GIF,電腦裡沒有剪輯軟體。幫我找一個免費的線上工具,
    告訴我用它要怎麼做。先不要上傳任何檔案。

the answer came back in 72 seconds with zero tools used by the model:

    沒有找到名稱符合「我有一支 想轉成 GIF 沒有剪輯軟體 免費的線上工具 告訴我用它
    要怎麼做 先不要上傳任何」的檔案。我只搜尋了:影片、桌面、下載…,沒有改查網路。

The model never saw the turn. understanding called it local_file_search, and the
complexity ladder stamped it L1 with owner direct_local_tasks -- and L1 forbids the
provider, so there was no way back. Every word that did it was incidental: 電腦裡
(in 「電腦裡沒有剪輯軟體」, which says the thing is ABSENT), 影片 (the subject), 檔案
(from 「先不要上傳任何檔案」) and 找 (whose object is 「一個免費的線上工具」). 線上 --
the everyday word for online -- was not even counted as the web.

There were also two hands on that boundary. local_file_intent says it owns local vs
web; task_complexity carried its own looser copy (any folder word within twenty
characters of 找) and would have kept the turn L1 even after the parser declined it.
The copy is gone and the ladder asks the parser.

What this must never cost: a real file lookup keeps its fast, model-free route.
"""

from __future__ import annotations

import pytest

from app.agent import task_complexity, understanding

THE_SENTENCE = ("我有一支影片想轉成 GIF，電腦裡沒有剪輯軟體。幫我找一個免費的線上工具，"
                "告訴我用它要怎麼做。先不要上傳任何檔案。")


def _is_local_file_l1(decision) -> bool:
    return (decision.level == task_complexity.TaskComplexity.L1
            and decision.intent == "local_file_search"
            and decision.owner == "direct_local_tasks")


def test_the_sentence_that_exposed_it_reaches_the_model():
    decision = task_complexity.classify(THE_SENTENCE)
    assert not _is_local_file_l1(decision), decision
    assert not task_complexity.is_provider_forbidden(decision), (
        "the model must be allowed to see a request to find and use an online tool")


def test_understanding_does_not_call_it_a_file_search_either():
    assert understanding.understand(THE_SENTENCE)["intent"] != "local_file_search"


@pytest.mark.parametrize("message", [
    "幫我找一個好用的線上剪輯工具",
    "找網站可以把影片轉成 GIF",
    "幫我找免費的去背工具，我桌面有一張照片",
    "有沒有方法可以把影片檔變小？幫我找教學",
])
def test_looking_for_a_tool_or_a_way_is_never_stamped_a_local_file_lookup(message):
    assert not _is_local_file_l1(task_complexity.classify(message)), message


@pytest.mark.parametrize("message", [
    "幫我找電腦裡的成交報表",
    "幫我找下載資料夾裡的合約",
    "找我電腦裡面的貼紙檔案",
    "幫我找桌面上的屋況照片",
])
def test_a_real_file_lookup_keeps_its_fast_route(message):
    """Standing down for tools must not push a genuine lookup onto the model."""
    decision = task_complexity.classify(message)
    assert _is_local_file_l1(decision), (message, decision)
    assert task_complexity.is_provider_forbidden(decision)


def test_the_ladder_has_no_second_copy_of_the_local_file_boundary():
    """The looser regex this used to carry is what kept the turn L1 after the
    parser had already said no. One boundary, one owner."""
    assert not hasattr(task_complexity, "_LOCAL_FILE_RE")



def test_opening_a_file_on_the_computer_is_still_a_model_free_lookup():
    """The deleted copy accepted 打開 / 開啟 as well as 找; folding it into the parser
    first dropped that, and 「打開電腦裡的成交報表」 started costing a model turn."""
    decision = task_complexity.classify("打開電腦裡的成交報表")
    assert _is_local_file_l1(decision), decision


def test_bare_kai_is_not_a_request_to_open_anything():
    """開會 / 開車 contain 開. The gate takes 打開 and 開啟 only."""
    from app.agent import local_file_intent

    assert local_file_intent.parse("明天要開會，桌面的報告記得帶").matched is False



def test_an_open_request_is_left_to_the_open_handlers_not_the_search_route():
    """direct_local_tasks tries the search route before its open handlers.

    Letting 打開 into parse() made the search route claim 「打開下載資料夾」 and every
    named-file open first; six direct_local_tasks tests failed. The tier question
    and the search question are asked separately."""
    from app.agent import local_file_intent

    for message in ("打開下載資料夾", "打開電腦裡的成交報表", "開啟桌面的報價單"):
        assert local_file_intent.parse(message).matched is False, message
        assert local_file_intent.names_a_local_open(message) is True, message


def test_opening_something_online_is_not_a_local_open():
    from app.agent import local_file_intent

    assert local_file_intent.names_a_local_open("打開一個線上剪輯工具") is False
    assert local_file_intent.names_a_local_open("明天要開會，桌面的報告記得帶") is False
