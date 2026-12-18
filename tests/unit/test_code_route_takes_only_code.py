"""Only a request for code itself goes to the code-writing web chat.

Since 0.1.89 a code request is sent to the Claude web page and its answer IS the reply.
The route used the hint classifier (any 「程式」/「python」 in the text): replayed over the
owner's 1,882 real requests (2026-11-09) it sent 21 there and only three asked for code -
「幫我關掉開機自動啟動的程式」, 「現在開著哪些程式？」, 「Python 最新版本是多少」 and a
python.org link would each have been answered by another AI's essay instead of done.
"""

from __future__ import annotations

import time

import pytest

from app.agent import task_brains, task_complexity

CODE = [
    "幫我寫一個 Python 程式，列出一個資料夾（含子資料夾）裡超過 100MB 的檔案，照大小由大到小排",
    "幫我寫一段 python 程式，算 1 到 100 的總和並印出來",
    "寫一段 JavaScript 讓按鈕變色", "幫我寫一個網站", "幫我做一個簡單的網頁",
    "幫我 debug 這段程式碼", "用 python 寫一個爬蟲抓 591 的資料", "幫我寫一個 Excel 巨集，把 A 欄排序",
    "解釋一下這段程式碼在做什麼", "幫我寫個 SQL 查詢", "幫我修正這個 bug：\n```\nprint(x\n```",
    "幫我寫一個 powershell 腳本把桌面備份", "給我一段 python 範例讀 csv", "這段程式碼哪裡錯了",
]
NOT_CODE = [
    # the owner's own requests the old rule sent away
    "幫我關掉開機自動啟動的程式", "現在開著哪些程式？", "我的電腦有什麼程式", "我現在最前面的是哪個程式",
    "我的電腦開機很慢，哪些程式會開機自動執行", "幫我打開 Word 這個程式，我要 key 資料",
    "Python 最新版本是多少", "把 python 那個監看停掉", "幫我看一下這個網頁在講什麼：https://www.python.org/about/",
    "幫我盯著 https://www.python.org/about/ 這個網頁，有更新就通知我",
    "用 Python 幫我算 1 到 100 的總和", "用 Python 幫我列出我下載資料夾裡的檔名", "幫我跑一段 python 程式，算 1 到 100 的總和",
    "幫我做一個 QR code，連到 https://twfzai.com",
    # writing that is not code
    "幫我寫一支短影音腳本，介紹楊梅的房子", "幫我寫直播腳本", "幫我寫一封信給客戶", "小言好像有 bug", "幫我更新防毒程式",
]


@pytest.mark.parametrize("text", CODE)
def test_code_itself_goes_to_the_code_chat(text):
    assert task_complexity.asks_to_write_code(text)


@pytest.mark.parametrize("text", NOT_CODE)
def test_everything_else_stays_with_the_owners_brain(text):
    assert not task_complexity.asks_to_write_code(text)


@pytest.mark.task_brains_live
def test_the_route_uses_the_strict_definition(monkeypatch):
    monkeypatch.setattr(task_brains, "web_ai_for", lambda job: "claude_web")
    assert task_brains.web_ai_for_turn("幫我寫一段 python 程式，算 1 到 100 的總和並印出來", "c1") == "claude_web"
    for text in ("幫我關掉開機自動啟動的程式", "Python 最新版本是多少", "幫我寫直播腳本"):
        assert task_brains.web_ai_for_turn(text, "c1") == ""


@pytest.mark.task_brains_live
def test_a_follow_up_names_the_code_not_any_change(monkeypatch):
    monkeypatch.setattr(task_brains, "web_ai_for", lambda job: "claude_web")
    monkeypatch.setitem(task_brains._LAST_CODE, "c2", (time.time(), "claude_web", "寫程式", "print(1)"))
    assert task_brains.web_ai_for_turn("第 3 行有錯", "c2") == "claude_web"
    assert task_brains.web_ai_for_turn("改成用 JavaScript", "c2") == "claude_web"
    assert task_brains.web_ai_for_turn("改成印出 0 到 9", "c2") == "claude_web"
    for text in ("把桌面的檔案改成按日期排", "幫我把開機程式關掉", "幫我剪這段影片", "加上明天的行程",
                 "把鬧鐘改成七點", "音量改成一半"):
        assert task_brains.web_ai_for_turn(text, "c2") == "", text


@pytest.mark.task_brains_live
def test_after_a_code_answer_a_language_named_is_not_a_follow_up(monkeypatch):
    """For half an hour after a code answer any sentence holding 「python」 or 「程式」 went
    back to the code chat with the old program (review, 2026-11-11)."""
    monkeypatch.setattr(task_brains, "web_ai_for", lambda job: "claude_web")
    monkeypatch.setitem(task_brains._LAST_CODE, "c3", (time.time(), "claude_web", "寫程式", "print(1)"))
    task_brains._ANSWERED_SINCE.discard("c3")
    for text in ("Python 最新版本是多少", "幫我安裝 Python", "Excel 的函式怎麼用", "這個網站出現錯誤",
                 "幫我下載 Node", "Java 跟 Python 哪個比較好"):
        assert task_brains.web_ai_for_turn(text, "c3") == "", text
    for text in ("跑不起來，出現 NameError", "這段程式幫我加上註解", "Python 改成用 JavaScript 寫",
                 "執行結果有錯誤", "為什麼"):
        assert task_brains.web_ai_for_turn(text, "c3") == "claude_web", text


@pytest.mark.task_brains_live
def test_a_short_change_is_about_the_code_only_straight_after_it(monkeypatch):
    """A reminder booked in between: 「改成四點」 is the reminder's, never the program's."""
    monkeypatch.setattr(task_brains, "web_ai_for", lambda job: "claude_web")
    monkeypatch.setitem(task_brains._LAST_CODE, "c4", (time.time(), "claude_web", "寫程式", "print(1)"))
    task_brains._ANSWERED_SINCE.discard("c4")
    assert task_brains.web_ai_for_turn("改成四點", "c4") == ""            # a clock, even straight after
    assert task_brains.web_ai_for_turn("再短一點", "c4") == "claude_web"
    task_brains.note_reply("c4", "task_brain_web")                       # the code answer itself
    assert task_brains.web_ai_for_turn("再短一點", "c4") == "claude_web"
    task_brains.note_reply("c4", "reminder_created")                     # something else was answered
    assert task_brains.web_ai_for_turn("再短一點", "c4") == ""
    assert task_brains.web_ai_for_turn("為什麼", "c4") == ""
    assert task_brains.web_ai_for_turn("剛剛那段程式再短一點", "c4") == "claude_web"   # it points at the code
    task_brains._ANSWERED_SINCE.discard("c4")


# ---- talk ABOUT writing code is not a request for code (installed log, 2026-11-11) -----
# The owner explained 小言 to a visitor; two of those sentences each opened a chat with
# Claude in his browser and typed the sentence into it.

import pytest as _pytest

from app.agent import task_complexity as _tc


@_pytest.mark.parametrize("said", [
    "我們沒有自己寫自己的程式",
    "我們沒有自己寫自己的程式我沒有自己去",
    "我寫這個其中一個原因就是 API 要解 API",
    "我昨天寫了一個程式",
    "他們公司自己寫程式",
    "你會寫程式嗎",
])
def test_saying_that_somebody_wrote_code_asks_for_none(said):
    assert not _tc.asks_to_write_code(said)


@_pytest.mark.parametrize("said", [
    "幫我寫一個 Python 程式，列出大於100MB的檔案",
    "寫一個網站給我",
    "用 JavaScript 寫一個倒數計時器",
    "可以幫我寫個小程式嗎",
    "我想寫一個 Python 程式處理 Excel",
    "我要你寫一段 SQL",
    "你可以寫一個爬蟲嗎",
    "這段程式碼哪裡錯了",
    "我的 code 跑不動 為什麼",
    "麻煩你幫我修正這段 Python",
])
def test_asking_for_code_still_does(said):
    assert _tc.asks_to_write_code(said)


def test_a_web_chat_stopped_by_the_next_words_is_not_kept_as_a_stop(monkeypatch):
    from app.agent import cancellation, interrupt_controller as ic

    for kind, over in (("new_task", True), ("amend", True), ("correct", True), ("cancel", False), ("", False)):
        monkeypatch.setattr(cancellation, "status", lambda cid, k=kind: {"interrupt": k})
        assert ic.taken_over("c") is over, kind
