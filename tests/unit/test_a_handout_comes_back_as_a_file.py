"""「幫我做一份給長輩看的防詐講義，字要大、一頁就好」 came back as chat text and the
advice 「您可以直接複製列印出來」.

小言 had create_document and create_pdf exposed the whole time. Telling the owner to
copy and paste is asking them to do the last step by hand.

The loop is nudged to make the file, and a nudge is advice, not a mechanism — it
still did not, so the file is produced deterministically after the fact when the turn
asked for something meant to be printed and no file came out of it.
"""

from __future__ import annotations

import pytest

from app.agent import document_output, loop


@pytest.mark.parametrize("message", [
    "幫我做一份給長輩看的防詐講義，字要大、一頁就好",
    "幫我做一份防詐宣傳單",
    "幫我做一份社區公告，印出來貼在公佈欄",
])
def test_a_printed_thing_is_recognised(message):
    assert loop._wants_a_handout(message) is True, message


@pytest.mark.parametrize("message", [
    "幫我寫一篇貼文",
    "幫我做一張 Excel 記錄帶看",
    "幫我查行情",
    "做一份報告存成 word",          # already an explicit export request
])
def test_other_work_is_not_treated_as_a_handout(message):
    assert loop._wants_a_handout(message) is False, message


def test_the_nudge_only_appears_when_the_tools_are_on_the_table():
    tools = [{"name": "create_document"}, {"name": "create_pdf"}]
    assert loop._handout_note("幫我做一份防詐講義印給長輩", tools)
    assert loop._handout_note("幫我做一份防詐講義印給長輩", [{"name": "web_search"}]) == ""
    assert loop._handout_note("幫我查行情", tools) == ""


def test_the_file_is_named_after_the_content_not_the_opening_sentence():
    """The first line of a composed handout is a lead-in, so the file came out called
    「BOSS，這是一份適合印出來或用手機傳給長輩看的「大字版防詐一頁講義」：.docx」."""
    body = ("BOSS，這是一份適合印出來或用手機傳給長輩看的「大字版防詐一頁講義」：\n\n"
            "【看到這些，絕對是詐騙！】\n・假冒檢警")
    assert document_output._handout_title(body) == "看到這些，絕對是詐騙"
    assert document_output._handout_title("【銀髮防詐守則】三不三要\n・聽") == "銀髮防詐守則"
    assert document_output._handout_title("防詐三步驟\n・聽") == "防詐三步驟"


def test_a_failed_document_never_costs_the_answer(monkeypatch):
    from app.agent import executor

    def boom(*args, **kwargs):
        raise RuntimeError("no python-docx")

    monkeypatch.setattr(executor, "run_tool", boom)
    assert document_output.make_handout("內容", "conv")["ok"] is False


def test_an_empty_body_produces_nothing():
    assert document_output.make_handout("", "conv")["ok"] is False


def test_a_helper_word_is_not_a_place():
    """Pre-existing, found while checking whether the handout change broke anything:
    「幫我查一下今天的天氣」 was answered 「我找不到「一下」這個地點」. The lead-ins were
    stripped in written order, so 「幫我查」 came off before 「查一下」 could."""
    from app.agent import weather_direct

    assert weather_direct._location("幫我查一下今天的天氣") != "一下"
    assert weather_direct._location("幫我看一下天氣") != "一下"
    assert weather_direct._location("幫我查台北的天氣") == "台北"
    assert weather_direct._location("幫我查一下台北的天氣") == "台北"


def test_an_ordinary_quote_is_not_a_title():
    """「」 is a normal quote in Chinese prose: the body said 用「舊電話」打回去 and
    the file came out called 舊電話."""
    body = ("這是一份單頁防詐講義：" + chr(10)
            + "【簡單三步驟】" + chr(10)
            + "・破解：用「舊電話」打回去")
    assert document_output._handout_title(body) == "簡單三步驟"


def test_the_file_is_named_after_what_the_owner_called_it():
    """The most reliable name is in the REQUEST. A composed handout opens with a
    lead-in, so the file came out called
    「這是一份適合長輩閱讀的單頁防詐講義，字體已放大，.docx」."""
    title = document_output._title_from_request
    assert title("幫我做一份給長輩看的防詐講義，字要大") == "防詐講義"
    assert title("幫我做一份防詐宣傳單") == "防詐宣傳單"
    assert title("幫我做一份社區公告，印出來貼在公佈欄") == "社區公告"
    assert title("幫我查今天的行情") == ""
