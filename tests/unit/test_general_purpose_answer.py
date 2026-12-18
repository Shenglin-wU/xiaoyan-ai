"""「你能做什麼」 is answered as what 小言 is: a general-purpose agent on this computer.

Owner, 2026-11-11 (installed 0.1.91): 「我要他是通用型 AI AGENT，但怎麼會告訴我搜尋房地產
資訊、抓取比價資料、下載網頁檔案？還有他的實際能使用功能只有 13 項？」

What happened: 「告訴他你能做到什麼」 was heard as 「告訴你們做到什麼」, missed the fixed
answer and went to the model, which listed nine things from the few tools that turn
carried, slanted to the owner's trade. The formatter then lost the list's indentation,
so the four headings became items, and the voice said 「共 13 項，清單在畫面上」.
"""

from __future__ import annotations

import pytest

from app.agent import capability_inquiry as ci
from app.agent import response_formatter, understanding
from app.agent import voice_response_planner as vrp

REPLY = """簡單說，只要是您平常坐在電腦前能做的事，我幾乎都能幫您代勞：

1. **瀏覽器操作與社群管理**
   * 自動打開網頁、登入過的後台。
   * 幫您點擊按鈕、填寫表單。
   * 搜尋資訊、下載網頁檔案。

2. **Windows 桌面與軟體操作**
   * 開啟電腦裡的程式。
   * 切換視窗、打字、螢幕截圖。

3. **本機檔案整理與處理**
   * 搜尋、讀取、批次改名。
   * 讀寫 Excel、Word、PDF。

您現在有哪件事想先讓我試試看嗎？"""


@pytest.mark.parametrize("said", [
    "你能做什麼", "你可以幫我做什麼", "告訴你們做到什麼", "告訴他你能做到什麼", "跟大家介紹一下你會做什麼",
    "介紹一下你的功能", "你的功能有哪些", "你做得到什麼",
])
def test_the_question_gets_the_fixed_answer_however_it_is_put(said):
    assert ci.is_inquiry(said) and ci.is_general_question(said)


@pytest.mark.parametrize("said", [
    "告訴我明天天氣", "告訴他我晚點到", "跟他說我做到一半", "你能幫我做一份簡報嗎", "你會做菜嗎",
    "介紹一下這個功能怎麼用", "幫我做什麼好呢，先整理桌面吧",
])
def test_a_request_or_another_question_is_not_that_question(said):
    assert not ci.is_general_question(said)


def test_the_answer_says_what_it_is_then_every_kind_of_work(monkeypatch):
    monkeypatch.setattr(ci, "_on_hand", lambda: set())          # not known: nothing is left out
    answer = ci.general_answer()
    assert answer.startswith(ci.OPENING) and answer.rstrip().endswith(ci.CLOSING)
    for kind in ("查資料", "網頁", "這台電腦", "整理檔案", "做文件", "做圖", "剪影片", "寫程式", "提醒", "其他 AI"):
        assert kind in answer, kind
    assert "這些只是例子" in answer                               # a list of examples, not the whole of it
    assert "房地產" not in answer and "實價登錄" not in answer      # nobody's trade in particular


def test_only_what_this_computer_offers_is_claimed(monkeypatch):
    monkeypatch.setattr(ci, "_on_hand", lambda: {"web_search", "file_list"})
    lines = ci.catalogue_lines()
    assert any("查資料" in ln for ln in lines) and any("整理檔案" in ln for ln in lines)
    assert any("寫和改文字" in ln for ln in lines)                # the model itself: always
    assert not any("剪影片" in ln or "做圖" in ln or "其他 AI" in ln for ln in lines)


def test_every_tool_named_in_the_catalogue_exists():
    from app.tools import registry

    registry.ensure_loaded()
    known = set(registry.all_tool_names())
    for needs, line in ci._CATALOGUE:
        assert set(needs) <= known, (line, set(needs) - known)


def test_the_spoken_answer_is_a_sentence_not_a_count():
    assert "項" not in ci.SPOKEN and "清單" not in ci.SPOKEN
    assert "都可以交給我" in ci.SPOKEN


@pytest.mark.parametrize("said", ["你除了查資料還會什麼", "你的功能只有這些嗎", "你是通用型的AI嗎"])
def test_a_question_about_its_abilities_is_answered_from_what_it_is(said):
    """It was research (the 查資料 in it): 17 s on the web, other products' feature lists."""
    u = understanding.understand(said, {})
    assert u.get("intent") != "research" and "research" not in (u.get("requested_actions") or [])
    note = ci.loop_note(said)
    assert "通用型" in note and "不要只依這一回合手上的工具" in note and "剪影片" in note


def test_an_ordinary_request_gets_no_catalogue():
    assert ci.loop_note("幫我查台北明天天氣") == "" and ci.loop_note("幫我做一份簡報") == ""
    assert understanding.understand("你會查資料嗎，幫我查一下台積電股價", {}).get("intent") != "chat_or_unknown"


# ---- the list on screen and in the voice ------------------------------------------------


def test_headings_stay_headings_when_their_items_are_indented():
    out = response_formatter.format_reply(REPLY)
    kinds = [b["type"] for b in out["content_blocks"]]
    assert kinds == ["paragraph", "heading", "list", "heading", "list", "heading", "list", "paragraph"]
    assert "・瀏覽器操作與社群管理" not in out["display_text"]


def test_groups_under_headings_are_not_counted_aloud():
    out = response_formatter.format_reply(REPLY)
    for text in (out["display_text"], REPLY):
        spoken = vrp.to_speakable(text)
        assert "共" not in spoken and not any(ch.isdigit() for ch in spoken), spoken
        assert spoken.endswith("細項在畫面上。") and "瀏覽器操作" not in spoken


def test_a_count_is_said_of_things_listed_and_of_nothing_else():
    say = vrp.to_speakable
    assert "共 3 項，清單在畫面上" in say("找到這些：1. 甲 2. 乙 3. 丙")
    assert "共 4 項，清單在畫面上" in say("下載資料夾裡的檔案：\n・甲.pdf\n・乙.docx\n・丙.xlsx\n・丁.png")
    kinds = say("我能幫你處理的包括：\n・操作電腦與網頁\n・整理檔案\n・寫和改文字\n・剪影片")
    assert "共" not in kinds and kinds.endswith("細項在畫面上。")
    steps = say("做法如下：\n1. 先備份\n2. 再更新\n3. 最後重開機")
    assert "共" not in steps
