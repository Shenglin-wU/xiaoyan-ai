"""Unit tests for the Task Understanding module (§2–§4, §16). Offline, no browser."""

from app.agent import understanding as u


def test_reasoning_intents_are_classified_by_general_goal_shape():
    cases = {
        "幫我評估值不值得換工作": "decision_support",
        "幫我想三個朗朗上口的品牌名稱": "creative_generation",
        "你覺得現在這個時機適合進場買股票嗎": "financial_guidance",
    }
    for text, expected in cases.items():
        assert u.understand(text, {})["intent"] == expected


def test_broad_content_words_do_not_override_more_specific_intents():
    assert u.understand("幫我搜尋楊梅美食", {})["intent"] == "open_result"
    assert u.understand("把桌面檔案整理分類", {})["intent"] == "organize"
    deleted = u.understand("刪除下載資料夾內所有檔案", {})
    assert deleted["intent"] == "delete_files"
    assert deleted["clarification_required"] is True
    assert u.understand("比較這三個方案的優缺點", {})["intent"] == "decision_support"


def test_option_recommendation_is_decision_support_not_raw_search():
    out = u.understand(
        "我是仲介業務，想免費推廣物件，FB 有做了，還有哪些人流多、觸及率高的平台？",
        {},
    )

    assert out["intent"] == "decision_support"
    assert out["constraints"]["synthesize_options"] is True
    assert out["constraints"]["avoid_raw_search_results"] is True
    assert out["constraints"]["prefer_free_options"] is True
    assert "可採用的選項" in out["requested_outputs"]
    assert "搜尋結果只能作為依據，不能直接當成答案" in out["success_conditions"]
    assert out["clarification_required"] is False
    assert "縣市" not in out["missing_information"]
    assert "road" not in out["entities"]


def test_related_option_followup_keeps_the_same_task():
    from app.agent import task_state

    first = u.understand(
        "我是仲介業務，想在網路上免費推廣物件，FB 有做了，還有哪些平台？",
        {},
    )
    prior = task_state.build({}, first, "option-followup")
    second = u.understand(
        "除了這些還有哪些社群廣告可以做？",
        {
            "previous_task_summary": "房仲物件免費社群推廣平台建議",
            "task_entities": prior["entities"],
        },
    )
    current = task_state.build(prior, second, "option-followup")

    assert second["intent"] == "decision_support"
    assert second["implicit_context"]["reference_type"] == "related"
    assert current["task_id"] == prior["task_id"]


def test_common_app_url_finance_and_creative_phrasing():
    assert u.understand("打開 LINE", {})["intent"] == "open_app"
    assert u.understand("讀這個網址在講什麼 https://example.com/a", {})["intent"] == "open_result"
    assert u.understand("現在適合買台積電嗎", {})["intent"] == "financial_guidance"
    assert u.understand("幫品牌取三個名字", {})["intent"] == "creative_generation"


def test_extract_taiwan_address():
    e = u.extract_address("幫我調查桃園市楊梅區中正路275巷附近的實價登錄")
    assert e["city"] == "桃園市"
    assert e["district"] == "楊梅區"
    assert e["road"] == "中正路"
    assert e["lane"] == "275巷"
    assert e["location_text"].startswith("桃園市楊梅區中正路")


def test_understand_research_real_estate():
    out = u.understand("幫我調查桃園市楊梅區中正路275巷附近的實價登錄")
    assert out["intent"] == "research"
    assert out["entities"]["data_type"] == "實價登錄"
    assert out["constraints"]["nearby"] is True
    assert out["constraints"]["prefer_official_source"] is True
    assert "附上來源" in out["success_conditions"]
    # nearby with no explicit distance → assume smallest queryable scope, don't block
    assert any("附近" in a for a in out["assumptions"])
    assert out["clarification_required"] is False


def test_understand_missing_city_asks_or_assumes():
    # road given, no city, no default region → city flagged missing
    out = u.understand("幫我找一下中正路附近最近賣多少")
    assert out["intent"] == "research"
    assert "縣市" in out["missing_information"]
    # with a stored default region it should assume instead of asking
    out2 = u.understand("幫我找一下中正路附近最近賣多少",
                        context={"user_default_region": "桃園市"})
    assert "縣市" not in out2["missing_information"]
    assert any("桃園市" in a for a in out2["assumptions"])


def test_bare_lookup_asks_for_subject_instead_of_reusing_previous_task():
    context = {
        "previous_task_summary": "桃園市楊梅區實價登錄",
        "task_entities": {"city": "桃園市", "district": "楊梅區"},
    }
    for text in ("幫我查一下", "麻煩查詢一下", "可以幫我找找嗎"):
        out = u.understand(text, context=context)
        assert out["intent"] == "research"
        assert out["clarification_required"] is True
        assert out["missing_information"] == ["查詢主題"]
        assert out["clarify_question"] == "你想查什麼？請告訴我主題或關鍵字。"
        assert u.lookup_subject_missing(text, context) is True


def test_lookup_with_subject_and_explicit_reference_do_not_over_clarify():
    assert u.understand("幫我查一下今天台北天氣", {})["clarification_required"] is False
    referenced = u.understand(
        "幫我查一下剛剛那個",
        {"previous_task_summary": "房市新聞", "last_candidates": [{"name": "第一篇"}]},
    )
    assert referenced["implicit_context"]["resolved"] is True
    assert referenced["clarification_required"] is False


def test_resolve_implicit_ordinal_uses_last_candidates():
    ctx = {"last_candidates": [{"name": "第一家雞排"}, {"name": "第二家雞排"}],
           "previous_task_summary": "楊梅附近的雞排", "previous_intent": "open_result"}
    r = u.resolve_implicit_context("第二家的地圖給我", ctx)
    assert r["resolved"] and r["reference_type"] == "ordinal"
    assert r["resolved_target"]["name"] == "第二家雞排"
    # full understand keeps the previous intent rather than guessing a new place
    out = u.understand("第二家的地圖給我", context=ctx)
    assert out["intent"] == "open_result"


def test_resolve_implicit_negation_and_demonstrative():
    assert u.resolve_implicit_context("不是這個，換一個", {})["reference_type"] == "negation"
    assert u.resolve_implicit_context("打開剛剛那個", {})["reference_type"] == "demonstrative"
    assert u.resolve_implicit_context("下一個", {})["reference_type"] == "next"
    assert u.resolve_implicit_context("再試一次", {})["reference_type"] == "retry"


def test_should_clarify_high_risk_deletes():
    out = u.understand("把沒用的檔案都刪掉")
    assert out["intent"] == "delete_files"
    assert out["risk_level"] == "high"
    assert out["clarification_required"] is True


def test_should_not_clarify_low_risk_media():
    out = u.understand("幫我播放一些放鬆的音樂")
    assert out["intent"] == "play_media"
    assert out["risk_level"] == "low"
    assert out["clarification_required"] is False  # pick a reasonable track autonomously


def test_detect_goal_mismatch_user_negation():
    out = u.understand("幫我播放周杰倫的歌")
    m = u.detect_goal_mismatch(out, {"success": True, "data": {}}, user_text="不是這個")
    assert m["mismatch"] and m["reason"] == "user_negation"


def test_detect_goal_mismatch_wrong_field():
    out = u.understand("把縣市設成桃園市")
    m = u.detect_goal_mismatch(out, {"success": False, "error_type": "wrong_interaction_type"})
    assert m["mismatch"] and m["reason"] == "wrong_field_interaction"
    # original goal is preserved, never discarded
    assert m["keep_goal"] == out["goal"]


def test_understand_returns_full_schema_keys():
    out = u.understand("打開記事本")
    for key in ("original_text", "normalized_request", "intent", "goal", "entities",
                "constraints", "assumptions", "missing_information", "risk_level",
                "clarification_required", "confidence", "preferred_response_mode",
                "success_conditions"):
        assert key in out
    assert out["intent"] == "open_app"
    assert 0.0 <= out["confidence"] <= 1.0


def test_market_words_are_not_misread_as_taiwan_districts():
    for text in ("幫我查房市行情", "分析股市走勢", "找附近夜市", "比較都市發展"):
        out = u.extract_address(text)
        assert out.get("district") not in {"房市", "股市", "夜市", "都市"}


def test_network_strategy_words_are_not_misread_as_taiwan_roads():
    for text in (
        "我想在網路上推廣物件",
        "有哪些免費通路可以增加觸及",
        "我在線路上投放廣告",
        "分析社群行銷思路",
    ):
        assert "road" not in u.extract_address(text)


def test_real_road_queries_still_request_location_when_city_is_missing():
    out = u.understand("查中正路大樓均價", {})

    assert out["intent"] == "research"
    assert out["entities"]["road"] == "中正路"
    assert out["clarification_required"] is True
    assert "縣市" in out["missing_information"]
