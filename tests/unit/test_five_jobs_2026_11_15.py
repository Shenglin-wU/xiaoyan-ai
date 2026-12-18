"""What the first five-jobs benchmark found (2026-11-15, a new user on a free key):
a scam question opened LINE, 「下個月5號」 was asked 「大概多久之後？」, a lease named
租約.docx was not found for 「租約什麼時候到期」, and a scam question got 「這個任務需要 AI
判斷，我先停止」 while the free models were busy."""
from __future__ import annotations

import pytest

from app.agent import direct_local_tasks, one_off_time, router, routine_intent, scam_check


@pytest.mark.parametrize("said", [
    "我兒子傳LINE說他換新號碼，要我先匯三萬給他朋友",
    "有人傳LINE給我說中獎了，要我先付手續費",
    "我媽傳訊息說她手機掉了，要我先轉帳",
    "這封LINE是真的嗎：您好我是客服",
])
def test_a_message_someone_else_sent_is_never_sent_on(said):
    assert direct_local_tasks.tells_of_a_message_received(said)


@pytest.mark.parametrize("said", [
    "幫我用LINE跟媽媽說我晚點到",
    "傳LINE給老婆：今天加班",
    "幫我LINE老婆說今天加班",
    "在LINE上跟測試聯絡人說測試",
])
def test_a_message_to_send_is_still_one(said):
    assert not direct_local_tasks.tells_of_a_message_received(said)


@pytest.mark.parametrize("said", ["下個月5號提醒我繳信用卡費", "這個月20號提醒我交報告", "月底提醒我繳房租"])
def test_a_day_of_a_named_month_is_one_moment(said):
    assert one_off_time.names_a_day(said)
    got = routine_intent.classify(said)
    assert got.get("reason") != "vague_time" and got.get("kind") != "create_daily", got


def test_a_monthly_repeat_stays_a_repeat():
    assert routine_intent.classify("每個月5號提醒我繳信用卡費").get("kind") == "create_monthly"


def test_a_word_in_the_file_name_finds_the_document(tmp_path):
    from docx import Document

    from app.files import doc_index

    folder = tmp_path / "家裡文件"
    folder.mkdir()
    doc = Document()
    doc.add_paragraph("租賃期間自民國115年4月1日起至民國116年3月31日止。")
    doc.save(folder / "租約.docx")
    doc_index.refresh(str(folder))
    got = doc_index.search(["租約", "到期"], folder=str(folder))
    assert got["passages"] and got["passages"][0]["file"] == "租約.docx"
    assert doc_index.search(["保險"], folder=str(folder))["passages"] == []   # the folder name alone is no hit


@pytest.mark.parametrize("said,risk", [
    ("有人打電話說我的包裹卡在海關，要我先繳關稅才能領", "high"),
    ("我兒子傳LINE說他換新號碼，要我先匯三萬給他朋友", "high"),
])
def test_scams_told_in_ones_own_words_are_recognised(said, risk):
    assert scam_check.analyse(said)["risk"] == risk


def test_a_scam_question_is_answered_when_the_ai_is_busy():
    env = router._degraded_handle("有人打電話說我的包裹卡在海關，要我先繳關稅才能領", "c", brain_reason="busy")
    assert env and "詐騙" in env["friendly_message"] and env["meta"]["reason"] == "ai_offline_scam_check"
    assert "安全" not in env["friendly_message"].split("。")[0]
    assert router._scam_check_without_the_brain("幫我寫一封信給房東", "busy") is None
