"""Ordinary instructions get a real intent, and two wrong positives are gone.

Ten of fifteen everyday requests reached the model as chat_or_unknown - no requested
outputs, no plan. Worse, two were named WRONGLY: 「我上個月那份估價單放到哪裡去了」 became
fill_editor (放到 is a fill verb) and handed the completion gate [compose, fill_editor]
for a question about where a file is, and 「幫我把這些資料做成 Excel」 became research.

Every intent asserted here is backed by a real capability (create_* tools,
file_read_document, file_search_text, remove_background, the loan_calc skill, routines).
"""

from __future__ import annotations

import pytest

from app.agent import publish_intent, understanding


def _intent(text: str) -> str:
    return understanding.understand(text, context={}).get("intent")


def test_a_question_about_where_a_file_is_is_not_filling_an_editor():
    said = "我上個月那份估價單放到哪裡去了"
    assert publish_intent.classify(said)["level"] != publish_intent.FILL_EDITOR
    assert "fill_editor" not in publish_intent.classify(said)["requested_actions"]
    assert _intent(said) == "local_file_search"


def test_filling_an_editor_still_is():
    for said in ("把這篇放進發文框", "把草稿貼到貼文框", "幫我把這段文字放進去",
                 "幫我放進 FB 發文框"):
        assert publish_intent.classify(said)["level"] == publish_intent.FILL_EDITOR, said


def test_making_a_file_is_not_research():
    said = "幫我把這些資料做成 Excel"
    assert publish_intent.classify(said)["intent"] != "research"
    assert _intent(said) == "compose_document"


def test_research_is_still_research():
    for said in ("幫我整理最新的房市新聞", "研究一下台灣 AI 產業", "幫我查詢楊梅的成交行情"):
        assert _intent(said) in ("research", "financial_guidance"), said


@pytest.mark.parametrize("said,expected", [
    ("幫我摘要這份合約的重點", "read_document"),
    ("幫我看看這份 Word 裡面有沒有提到違約金", "read_document"),
    ("這份報告寫得如何？幫我看看", "read_document"),
    ("這張圖幫我去背", "edit_image"),
    ("幫我算一下貸款 1200 萬、利率 2.1%、30 年，月付多少", "financial_guidance"),
    ("這封簡訊是詐騙嗎", "safety_check"),
    ("下週三下午三點跟客戶開會，幫我排進行事曆", "schedule_task"),
    ("幫我把這篇文章翻成英文", "transform_text"),
    ("幫我做一份三頁的簡報", "compose_document"),
    ("幫我寫一封信給房東", "compose_document"),
    ("幫我把桌面的截圖都丟到一個資料夾", "organize"),
])
def test_an_everyday_instruction_is_named(said, expected):
    assert _intent(said) == expected, said


def test_the_sentences_the_release_corpus_expects_to_stay_unnamed():
    """New rules must not claim these: the understanding baseline gate expects
    chat_or_unknown, because a deterministic route (or plain chat) owns them."""
    for said in ("幫我截圖", "幫我算 35 42 50 的平均", "每天早上八點提醒我吃藥",
                 "現在幾點", "早安", "列出我桌面的檔案"):
        assert _intent(said) == "chat_or_unknown", said


def test_a_local_task_is_not_offered_the_web_at_all():
    """An intent with no channel entry falls to the unknown default
    [web_research, browser_dom, local_api]. `select` re-orders by the ladder so
    local_api was already first — but web research and DOM driving were still on
    the list for a task that only touches the disk. They are not offered now."""
    from app.agent import channel_selector

    for said in ("幫我摘要這份合約的重點", "我上個月那份估價單放到哪裡去了",
                 "這封簡訊是詐騙嗎", "幫我做一份三頁的簡報", "這張圖幫我去背",
                 "幫我把這篇文章翻成英文"):
        u = understanding.understand(said, context={})
        chosen = channel_selector.select(u)
        offered = {c["channel"] for c in chosen["ranked"]}
        assert chosen["primary"] == channel_selector.LOCAL_API, said
        assert offered == {channel_selector.LOCAL_API}, (said, offered)


def test_research_still_prefers_the_official_source():
    from app.agent import channel_selector

    u = understanding.understand("幫我研究台灣 AI 產業趨勢", context={})
    assert channel_selector.select(u)["primary"] == channel_selector.OFFICIAL_API


@pytest.mark.parametrize("said", [
    "幫我摘要這份合約的重點",
    "幫我做一份三頁的簡報",
    "這封簡訊是詐騙嗎",
    "我上個月那份估價單放到哪裡去了",
])
def test_a_named_intent_says_what_the_answer_must_contain(said):
    """An intent with no requested output leaves the turn nothing to finish against."""
    u = understanding.understand(said, context={})
    assert u.get("requested_outputs"), said


def test_the_honest_conditions_come_with_the_document_intents():
    u = understanding.understand("幫我摘要這份合約的重點", context={})
    joined = " ".join(u.get("success_conditions") or [])
    assert "讀不到" in joined, "reading a file it cannot read must be said, not guessed"
    made = understanding.understand("幫我做一份三頁的簡報", context={})
    assert any("存放位置" in c for c in made.get("success_conditions") or [])


@pytest.mark.parametrize("said,expected", [
    ("幫我把這些照片按日期分資料夾", "organize"),
    ("幫我把桌面清乾淨", "organize"),
    ("這個月的收據幫我整理成報帳表", "compose_document"),
    ("我要寄報價單給客戶，幫我寫好信件內容", "compose_document"),
    ("幫我把這兩個 Excel 合併成一個", "compose_document"),
    ("幫我把這張圖縮小一半", "edit_image"),
    ("幫我複製這段文字", "clipboard"),
    ("這個網站可以信任嗎", "safety_check"),
    ("幫我看看昨天的會議記錄寫了什麼", "read_document"),
    ("螢幕上這個錯誤訊息是什麼意思", "read_screen"),
])
def test_the_second_sweep_of_everyday_instructions(said, expected):
    """Sorting files and making a deliverable were classified as web research
    (整理 / 資料 are research words); the rest had no intent at all."""
    assert _intent(said) == expected, said


def test_capabilities_xiaoyan_does_not_have_stay_unnamed():
    """An intent is a promise. There is no audio transcription, no PC diagnosis,
    no restaurant booking and no printing, so these must NOT be named."""
    for said in ("幫我把這段錄音打成逐字稿", "我電腦好像變慢了，幫我看看",
                 "幫我訂下週五晚上七點兩位的餐廳", "幫我把剛剛那份文件印出來"):
        assert _intent(said) == "chat_or_unknown", said


def test_copying_a_file_is_not_the_clipboard():
    assert _intent("幫我複製這個檔案到桌面") != "clipboard"


def test_reading_the_screen_uses_the_desktop_not_the_web():
    from app.agent import channel_selector

    u = understanding.understand("螢幕上這個錯誤訊息是什麼意思", context={})
    offered = {c["channel"] for c in channel_selector.select(u)["ranked"]}
    assert channel_selector.WEB_RESEARCH not in offered
    assert channel_selector.DESKTOP_UIA in offered


def test_the_commonest_pronoun_points_at_context():
    """「把它改短一點」 resolved against nothing: 它 was missing from the pointing
    words, and so were the measure-word forms people use for a document."""
    ctx = {"last_candidates": [{"title": "楊梅一日遊", "url": "https://a.example/1"}],
           "previous_task_summary": "找楊梅的旅遊景點"}
    for said in ("把它改短一點", "剛剛那份文件再看一次", "這封幫我回覆", "把它刪掉"):
        assert understanding.resolve_implicit_context(said, ctx)["resolved"] is True, said
    assert _intent("把它改短一點") == "transform_text"


def test_other_options_is_not_a_pronoun():
    """其它 contains 它; a substring test would read 「還有其它選項嗎」 as pointing
    at the previous result."""
    assert understanding.resolve_implicit_context("還有其它選項嗎", {})["reference_type"] != "demonstrative"
