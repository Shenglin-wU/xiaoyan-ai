"""A reply may not say a file exists when none was made.

「Make me a spreadsheet with these expenses: 1200, 850, 430」 matched no rule, so the
turn reached the model with no tools, and it answered by printing a markdown table
and stating it had made the Excel file. Nothing had been created.

Two fixes, deliberately: the gap that caused it, and a guard for the shape, because
the next unmatched phrasing would do the same thing.
"""

from __future__ import annotations

from app.agent import completion_claim, task_complexity


def test_english_deliverables_are_recognised():
    for text in ("Make me a spreadsheet with these expenses: 1200, 850, 430",
                 "create a report about our sales",
                 "save this as a PDF",
                 "turn these notes into a Word document"):
        assert task_complexity.classify(text).reason == "bounded_deliverable", text


def test_talking_about_files_is_not_asking_for_one():
    for text in ("what is a spreadsheet", "I like Excel", "can you read PDFs?"):
        assert task_complexity.classify(text).reason != "bounded_deliverable", text


def test_a_claim_of_a_file_is_detected_in_both_languages():
    for text in ("BOSS，我已經幫你把這三筆開銷整理成一份 Excel 試算表了。",
                 "已存成 PDF 放在桌面。",
                 "I've created the spreadsheet for you."):
        assert completion_claim.claims_a_file(text), text


def test_an_ordinary_answer_is_not_a_claim():
    for text in ("這三筆開銷的總和是 2480 元。", "好的，我幫你查到三則新聞。",
                 "我沒辦法建立檔案。"):
        assert not completion_claim.claims_a_file(text), text


def test_an_unbacked_claim_is_corrected_and_the_content_kept():
    """The content the model wrote is usually worth keeping; it is the sentence about
    a file that is false, so the correction is appended rather than the answer dropped."""
    reply = "BOSS，我已經幫你整理成一份 Excel 試算表了。總計 2480 元。"
    corrected = completion_claim.correct_unbacked_claim(reply, produced_files=False)
    assert "總計 2480 元" in corrected
    assert "沒有真的建立檔案" in corrected


def test_saying_the_file_was_not_made_is_not_a_claim():
    """「…所以沒辦法幫你轉成 PDF 喔」 got 「更正：我其實沒有真的建立檔案」 appended - the
    correction called an honest reply false."""
    reply = "因為權限限制，我沒辦法讀取那個位置的檔案，所以沒辦法幫你轉成 PDF 喔。"
    assert completion_claim.correct_unbacked_claim(reply, produced_files=False) == reply
    assert not completion_claim.claims_a_file("我無法幫你建立 Word 檔")
    assert not completion_claim.claims_it_noted("這件我沒有記下來")
    assert completion_claim.claims_a_file("不用擔心，已經幫你做成 Excel 了")
    assert completion_claim.claims_it_noted("沒問題，已經幫你記下來了！")
    # A negation in ANOTHER clause does not cancel the claim.
    assert completion_claim.claims_a_file("上次失敗，這次已經幫你做成 Excel 了")
    assert completion_claim.claims_a_file("不會錯的，已經幫你存成 PDF 了")


def test_a_real_file_is_left_alone():
    reply = "BOSS，我已經幫你整理成一份 Excel 試算表了。"
    assert completion_claim.correct_unbacked_claim(reply, produced_files=True) == reply


def test_the_router_checks_before_trusting_the_claim():
    from pathlib import Path

    source = Path("app/agent/router.py").read_text(encoding="utf-8")
    assert "correct_unbacked_claim(" in source
    # The router and the loop use ONE test of whether a file was made: any executed
    # step used to count, so a web_search let a false 「海報已重新產生」 through.
    assert "step_made_a_file(" in source
    assert completion_claim.step_made_a_file({"tool": "desktop_screenshot", "success": True,
                                              "saved_file": True})
    assert not completion_claim.step_made_a_file({"tool": "web_search", "success": True})
    assert completion_claim.step_made_a_file({"tool": "create_image", "success": True})


def test_an_offer_of_a_file_is_not_a_claim_of_one():
    reply = "我可以幫你把 3 萬 5 的預算做成一張收支表存檔。"
    assert completion_claim.correct_unbacked_claim(reply, produced_files=False) == reply
    assert completion_claim.claims_a_file("已經幫你做成 Excel 了，可以直接打開。")

