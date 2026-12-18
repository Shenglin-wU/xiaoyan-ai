from app.agent import route_ownership, task_complexity


def test_l0_l1_are_provider_forbidden():
    for text in ("早安", "有聽到我說話嗎", "現在幾點", "幫我截圖", "打開 LINE"):
        decision = task_complexity.classify(text)
        assert decision.level in {task_complexity.TaskComplexity.L0, task_complexity.TaskComplexity.L1}
        assert task_complexity.is_provider_forbidden(decision)


def test_complex_tasks_are_classified_by_scope():
    assert task_complexity.classify("整理這份資料並建立 PDF").level == task_complexity.TaskComplexity.L2
    assert task_complexity.classify("研究今天房市並比較三個來源").level == task_complexity.TaskComplexity.L3
    assert task_complexity.classify("整理草稿，預覽後確認發布到 FB").level == task_complexity.TaskComplexity.L4
    assert task_complexity.classify("打開 FB 研究我的貼文風格").level == task_complexity.TaskComplexity.L3


def test_route_ownership_has_exactly_one_owner_per_intent():
    assert route_ownership.validate() == []
    matrix = route_ownership.as_dict()
    assert len(matrix) == len(route_ownership.ROUTE_OWNERSHIP_MATRIX)
    assert matrix["local_file_search"]["owner"] == "direct_local_tasks"
    assert matrix["research"]["owner"] == "agent_loop"


def test_composite_instruction_is_not_truncated_into_l1():
    """A two-part instruction must reach the loop, not be half-answered.

    Live probes on 0.1.17 showed the classifier taking the first clause and
    silently dropping the deliverable: 「…做成一個 Excel 檔」 answered only the
    maths, and 「查天氣，然後整理成一份文件」 even spliced the leftover clause
    into the location. L1 forbids the provider, so an over-claimed turn cannot
    recover — the classification itself has to be right.
    """
    L2 = task_complexity.TaskComplexity.L2
    assert task_complexity.classify(
        "幫我算這五筆成交價的平均和中位數：120萬、340萬、55萬、780萬、210萬，"
        "算完把結果做成一個 Excel 檔").level == L2
    assert task_complexity.classify(
        "現在幾點，順便幫我把今天的日期寫進一個文字檔").level == L2
    assert task_complexity.classify(
        "查一下楊梅的天氣，然後把結果整理成一份文件").level == L2


def test_l1_calculation_claims_only_what_the_skill_delivers():
    """L1 may claim only what the calculate skill really answers: claiming a sum it
    could not do dead-ended the turn at 「缺少必要資訊」 because L1 cannot fall through
    to the loop. Since 2026-10-22 a sentence that is only a sum IS answered there."""
    from app.agent.skills import calculate

    summed = task_complexity.classify("幫我算 12+34 等於多少")
    assert summed.level == task_complexity.TaskComplexity.L1 and summed.owner == "calculate_skill"
    assert "12 + 34 = 46" in calculate.run("幫我算 12+34 等於多少", "c1")["friendly_message"]
    # Amounts as said (「三千」) are read by the skill since 2026-11-09, so it claims them.
    said = task_complexity.classify("三千乘以二是多少")
    assert said.level == task_complexity.TaskComplexity.L1 and said.owner == "calculate_skill"
    assert "6,000" in calculate.run("三千乘以二是多少", "c1")["friendly_message"]
    assert task_complexity.classify("這個月的平均開銷大概多少").level == (
        task_complexity.TaskComplexity.L2)

    aggregate = task_complexity.classify("幫我算 120、340、55 的平均")
    assert aggregate.level == task_complexity.TaskComplexity.L1
    assert aggregate.owner == "calculate_skill"


def test_single_action_shortcuts_still_bypass_the_provider():
    for text in ("現在幾點", "幫我截圖", "打開 LINE", "楊梅天氣如何"):
        assert task_complexity.is_provider_forbidden(task_complexity.classify(text))


def test_plain_verbs_for_a_deliverable_are_not_conversation():
    """「做一個 Excel」/「建一個文字檔」 matched none of the compound verbs.

    They were classified as conversation, so the turn reached the model with zero
    tools — which Gemini answers with MALFORMED_FUNCTION_CALL and empty text, shown
    to the user as 「這次的回應被截斷了」.
    """
    L2 = task_complexity.TaskComplexity.L2
    for text in ("幫我建一個純文字檔叫 測試筆記", "幫我做一個 Excel，A 欄放 1 到 5",
                 "幫我寫一份報告", "幫我做一份 3 頁的簡報"):
        decision = task_complexity.classify(text)
        assert decision.level == L2, text
        assert decision.reason == "bounded_deliverable", text


def test_a_verb_character_inside_a_noun_is_not_a_deliverable_request():
    """學生報告 / 醫生文件 contain 生 but ask for nothing to be produced."""
    for text in ("學生報告怎麼評分", "醫生文件要準備什麼"):
        assert task_complexity.classify(text).reason == "semantic_response_required", text
