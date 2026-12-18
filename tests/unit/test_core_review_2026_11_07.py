"""Found by putting the 28 benchmark instructions to a paid and a free key (2026-11-07)."""

from __future__ import annotations

import pytest

from app.agent import capability_inquiry, quick_line


@pytest.mark.parametrize("text", ["你能幫我做哪些事？", "你會做什麼", "小言你有哪些功能", "你可以做些什麼呢",
                                  "那你能做啥", "你能幫我做什麼"])
def test_what_can_you_do_is_answered_at_once(text):
    # 「你能幫我做哪些事？」 went to the model: 81 s on a busy free key.
    assert capability_inquiry.is_inquiry(text) and capability_inquiry.is_general_question(text)
    assert "例如" in capability_inquiry.answer(text)


@pytest.mark.parametrize("text", ["你能幫我做一份簡報嗎", "你會做簡報嗎", "你做了什麼", "這週你幫我做了哪些事"])
def test_a_task_or_a_look_back_is_not_the_capability_question(text):
    assert not capability_inquiry.is_general_question(text)


def test_a_greeting_is_answered_with_the_same_greeting():
    # 「早安」 got 「在的，說吧，我聽著。」
    said = quick_line.say(quick_line.WAKE, "早安", ask=lambda *a: "在的，說吧，我聽著。")
    assert said.startswith("早安！")
    assert quick_line.say(quick_line.WAKE, "午安", ask=lambda *a: "")[:3] == "午安！"
    night = quick_line.say(quick_line.WAKE, "晚安", ask=lambda *a: "今天要交代什麼？")
    assert night.startswith("晚安") and "交代" not in night
    assert quick_line.say(quick_line.WAKE, "小言", ask=lambda *a: "我在。") == "我在。"


def test_a_stalled_round_does_not_give_the_next_model_the_reasoning_window(monkeypatch):
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "app" / "agent" / "loop.py"
    assert 'model_tier="" if stall_retries else _model_tier(provider)' in src.read_text(encoding="utf-8")


def test_a_content_search_can_be_kept_to_one_kind_of_file(tmp_path):
    from app.tools import documents

    (tmp_path / "租賃契約.txt").write_text("契約", encoding="utf-8")
    (tmp_path / "筆記.txt").write_text("這裡寫到契約", encoding="utf-8")
    mapped = documents._map_search_text({"root": str(tmp_path), "text": "契約", "kinds": ["pdf"]})
    assert mapped["kinds"] == [".pdf"]
    from app.files import workspace_policy

    original = workspace_policy.can_read
    workspace_policy.can_read = lambda p: True
    try:
        none = documents._search_text(mapped)
        both = documents._search_text(documents._map_search_text({"root": str(tmp_path), "text": "契約"}))
    finally:
        workspace_policy.can_read = original
    assert none.data["matches"] == [] and len(both.data["matches"]) == 2


# ── review of the code added since 11-05 ─────────────────────────────────────────
def test_a_count_is_corrected_only_when_it_introduces_the_list():
    from app.agent.list_count import correct_stated_count as fix

    listed = "\n1. a\n2. b\n3. c\n4. d"
    assert fix("這個社區總共有 2 間店面，附近生活機能如下：" + listed).startswith("這個社區總共有 2 間")
    assert fix("今天共有 3 封未讀信，我整理了重點：" + listed).startswith("今天共有 3 封")
    assert fix("共有以下 3 個：" + listed).startswith("共有以下 4 個")


@pytest.mark.parametrize("text, claimed", [
    ("我已經幫你寫好一篇要發布到 FB 的貼文，內容如下：", False),
    ("草稿已經整理好了，你看過 OK 我再幫你發出去。", False),
    ("已經寫好要PO上去的文章", False),
    ("文章已經成功在 Threads 發布上線了！", True),
    ("我已經幫你把貼文發出去了", True),
])
def test_a_draft_is_not_a_claim_that_it_was_posted(text, claimed):
    from app.agent import completion_claim

    assert completion_claim.claims_published(text) is claimed


@pytest.mark.parametrize("text, claimed", [
    ("只要跟我說「關掉收音」，我就不會再聽你說話。", False),
    ("在設定裡把麥克風關閉，小言就不會再收音。", False),
    ("錄影已經停止，麥克風也已經關閉。", False),
    ("麥克風已經關閉了。", True),
])
def test_how_to_switch_the_microphone_is_not_a_claim_it_was_switched(text, claimed):
    from app.agent import completion_claim

    assert completion_claim.claims_a_voice_switch(text) is claimed


def test_two_helpers_handing_to_each_other_stop_after_one_round(monkeypatch):
    from app.routines import helpers

    booked = []
    monkeypatch.setattr(helpers, "run_now", lambda name: booked.append(name) or True)
    data = {"甲": {"name": "甲", "duty": "整理新聞", "handoff_to": "乙", "notes": []},
            "乙": {"name": "乙", "duty": "寫摘要", "handoff_to": "甲", "notes": []}}
    monkeypatch.setattr(helpers, "_load", lambda: data)
    monkeypatch.setattr(helpers, "_save", lambda d: None)
    assert helpers.after_run(data["甲"], done=True, summary="好了") == "乙"
    assert helpers.after_run(data["乙"], done=True, summary="好了") == ""    # 甲 already worked on it
    assert booked == ["乙"]


@pytest.mark.parametrize("text", ["每天早上九點提醒我請助理整理報表", "明天下午三點提醒我要找專員簽約",
                                  "每週五下午五點提醒我交棒給同事"])
def test_a_reminder_that_mentions_an_assistant_is_still_booked(text):
    from app.agent import routine_intent

    assert str(routine_intent.classify(text).get("kind") or "").startswith("create"), text


def test_a_reminder_with_only_a_time_is_named_as_an_alarm():
    from app.agent import routine_intent

    for text in ("明天晚上七點提醒我", "以7點準時提醒我"):
        assert routine_intent.classify(text)["title"] == "時間到了", text


# ── the owner's own requests, replayed through the routes ────────────────────────
@pytest.mark.parametrize("text, intent", [
    ("用 Chrome 打開我的 Facebook 個人頁面，告訴我我最新一則貼文寫了什麼（只要看文字）", "open_app"),
    ("幫我打電話給房東說我明天要看房", "chat_or_unknown"),
    ("明天下午三點跟王經理開會，幫我排進行程，前30分鐘提醒我", "schedule_task"),
    ("把跟王經理開會那個行程刪掉", "schedule_task"),
    ("幫我想三個賣預售屋的短影片開場白", "chat_or_unknown"),
    ("幫我整理一下桌面，有點太亂了", "organize"),
    ("幫我打開youtube 我要看最新房地產新聞", "play_media"),
    ("我想看周杰倫的MV", "play_media"),
])
def test_watching_and_opening_are_not_read_into_other_words(text, intent):
    from app.agent import understanding

    assert understanding._classify_intent(text) == intent


@pytest.mark.parametrize("text, query", [
    ("我要工作音樂", "工作音樂"), ("換工作音樂", "工作音樂"), ("流行的歌", "流行歌"),
    ("播個周杰倫的歌來聽聽", "周杰倫的歌"),
])
def test_a_wish_for_music_is_played(text, query):
    from app.agent.skills import youtube_play

    assert youtube_play.build_target(text)["query"] == query


@pytest.mark.parametrize("text", ["快點待機", "待機休息", "你先待機休息", "你休息 有需要叫你", "快點帶機了"])
def test_standby_said_in_everyday_words(text):
    from app.agent import standby_intent

    assert standby_intent.is_standby(text)


@pytest.mark.parametrize("text", ["取消收音", "希望你不要再聽我的麥克風了"])
def test_microphone_off_said_in_everyday_words(text):
    from app.agent import voice_control_intent

    assert voice_control_intent.classify(text) == "disable"


@pytest.mark.parametrize("text, family", [
    ("聲音幫我調35", "system"), ("聲音太大了，再調小一點好了", "system"),
    ("把跟王經理開會那個行程刪掉", "system"), ("現在幾點，順便幫我把今天的日期寫進一個文字檔", "files"),
    ("停止錄音喔", "desktop"), ("我想看我FB發文數據", "social"),
    ("嗯 那個 播個周杰倫的歌來聽聽 然後音量小聲一點", "browser"),
])
def test_the_tools_a_request_needs_are_on_hand(text, family):
    from app.agent import tool_selection

    assert family in tool_selection.select_families(text, {}, "c-families")


def test_advice_about_posting_is_not_an_order_to_post():
    from app.agent import publish_intent

    assert publish_intent.classify("幫我分析一下Threads發布怎樣才可以增加流量").get("level") is None
    assert publish_intent.classify("我想看我FB發文數據").get("level") is None
    assert publish_intent.classify("幫我在脆發一篇今日新聞").get("level") == "publish_content"


def test_what_we_talked_about_and_a_feeling_need_no_lookup():
    from app.agent import freshness

    assert freshness.classify("我們最近三天聊過哪些事？")["tier"] == "C"
    assert freshness.classify("我好累喔 今天老闆又罵我")["tier"] == "C"


def test_the_rest_of_a_stop_sentence_is_still_done():
    from app.agent import interrupt_intent

    assert interrupt_intent.rest_after_stop("停止發布，FB頁面關掉") == "FB頁面關掉"
    assert interrupt_intent.rest_after_stop("停止發布") == ""
    assert interrupt_intent.rest_after_stop("停，然後把YouTube關掉") == "把YouTube關掉"


def test_news_topic_and_file_name_keep_only_what_was_meant():
    from app.agent import local_file_intent, router_news

    assert router_news._extract_news_topic("今天有什麼重要新聞 挑三則唸給我聽") == ""
    assert router_news._extract_news_topic("房地產 有嗎") == "房地產"
    assert local_file_intent.parse("幫我找電腦裡面的一個檔案檔按名稱是貼紙").query == "貼紙"


def test_a_read_timeout_is_a_stall_that_moves_to_another_model():
    import httpx

    from app.agent import loop

    # Free key: gemini-3.8-flash held a round 60 s and httpx raised ReadTimeout first.
    assert loop._nothing_came_back(httpx.ReadTimeout("The read operation timed out"))
    assert loop._nothing_came_back(TimeoutError("provider stalled (20.0s idle / 180s total)"))
    assert not loop._nothing_came_back(TimeoutError("provider exceeded hard limit"))
    assert not loop._nothing_came_back(ValueError("timed out"))


# ── accuracy benchmark, first run (27 of 30) ─────────────────────────────────────
def test_a_question_about_what_a_site_is_does_not_open_it():
    from app.agent import target_resolver

    for text in ("用一句話解釋什麼是實價登錄", "實價登錄是什麼"):
        assert target_resolver.resolve(text).get("task_type") != "real_price_query", text
    assert target_resolver.resolve("幫我查實價登錄 台中市西屯區文心路大樓成交價")["task_type"] == "real_price_query"
    assert target_resolver.resolve("打開實價登錄網站")["task_type"] == "real_price_query"


def test_a_parcel_message_with_a_hidden_link_is_called_likely_a_scam():
    from app.agent import scam_check

    for text in ("您的包裹地址有誤，請點 http://bit.ly/3xYz 更新，否則退回",
                 "【宅配通】您的包裹因地址不全無法配送，請於24小時內點擊 https://reurl.cc/abc 補填資料"):
        said = scam_check.summarise(scam_check.analyse(text))
        assert said.startswith("這則很可能是詐騙") or said.startswith("這很像詐騙"), said
        assert "安全" not in said.split("。")[0]


def test_a_date_is_answered_by_the_tool_itself_only_when_a_date_was_asked():
    from app.agent import turn_context
    from app.tools import calendar_tool

    turn_context.set_owner_text("2026 年 12 月 1 日是星期幾？")
    r = calendar_tool._calendar({"days": ["2026-12-01"]})
    assert r.data["answer_ready"] and "星期二" in r.data["answer_text"]
    # Looked up on the way to doing something: 「改成四點」 ended on 「明天是…」.
    turn_context.set_owner_text("改成四點")
    assert not calendar_tool._calendar({"days": ["明天"]}).data.get("answer_ready")


def test_an_answer_in_hand_is_the_reply_when_the_model_is_busy():
    from app.agent import loop

    steps = [{"tool": "calendar_info", "success": True, "answer_ready": True,
              "answer_text": "2026-12-01是星期二。", "summary": "x"}]
    assert loop._answer_in_hand(steps, True) == "2026-12-01是星期二。"
    assert loop._answer_in_hand(steps, False) == ""
    assert loop._answer_in_hand(steps + [{"tool": "web_search", "success": True}], True) == ""


# ── accuracy benchmark, third batch ──────────────────────────────────────────────
def test_the_edit_question_names_the_change():
    from app.agent import safety

    v = safety.evaluate("document_edit", {"path": r"C:\Users\example\Desktop\t\租約.docx",
                                          "replace": [{"old": "36,000", "new": "40,000"}]})
    assert v["requires_confirmation"] and v["summary"].startswith("改「租約.docx」：「36,000」改成「40,000」")
    v = safety.evaluate("spreadsheet_edit", {"path": r"C:\Users\example\Desktop\t\記帳.xlsx",
                                             "append_rows": [["2026-11-05", "停車", "100"]]})
    assert "最後加一列「2026-11-05、停車、100」" in v["summary"]


def test_plain_text_is_never_written_under_an_office_name(tmp_path):
    from app.tools import files

    r = files._write({"path": str(tmp_path / "記帳.xlsx"), "content": "a,b"})
    assert not r.success and r.error_type == "wrong_tool_for_file_type" and "spreadsheet_edit" in r.error_message
    assert not (tmp_path / "記帳.xlsx").exists()


def test_a_calculation_with_its_own_rate_needs_no_lookup():
    from app.agent import freshness

    assert freshness.classify("10 萬元、年利率 2%、每年複利，存 3 年後本利和是多少？")["tier"] == "C"
    assert freshness.classify("現在的房貸利率是多少？")["tier"] == "A"


def test_the_model_is_told_the_system_asks_once():
    from app.agent import loop

    assert "不要自己先用文字問「確定嗎／要我改嗎」" in loop.SYSTEM_PROMPT


def test_a_named_office_file_brings_the_document_tools():
    from app.agent import tool_selection

    for text in ("把租約.docx 裡的押金改成 40,000 元", "在記帳.xlsx 最後加一列"):
        assert "documents" in tool_selection.select_families(text, {}, "c-doc"), text


def test_the_file_just_made_is_named_to_the_next_turn():
    from app.agent import task_state

    state = task_state.update_after_turn({}, {"context_update": {"_made_files": [r"C:\x\飲品價目表.xlsx"]},
                                              "steps": []})
    said = task_state.compact_context(state)
    assert r"C:\x\飲品價目表.xlsx" in said and "不要另做一份" in said


def test_a_replacement_the_file_does_not_hold_is_not_asked_about(tmp_path):
    import docx

    from app.agent import safety

    d = docx.Document()
    d.add_paragraph("押金新台幣 36,000 元。")
    path = tmp_path / "租約.docx"
    d.save(path)
    guess = safety.evaluate("document_edit", {"path": str(path), "replace": [{"old": "50,000", "new": "40,000"}]})
    real = safety.evaluate("document_edit", {"path": str(path), "replace": [{"old": "36,000", "new": "40,000"}]})
    assert not guess["requires_confirmation"] and real["requires_confirmation"]


def test_forgetting_is_done_and_said_without_the_model():
    from app.agent import router, user_memory

    user_memory.capture("記住我的車牌是 ABC-1234")
    out = router._forget_only("忘記我的車牌", "c-forget")
    assert out and out["meta"]["reason"] == "memory_forgotten"
    from app.db import database

    assert not any("ABC-1234" in str(m.get("value")) for m in database.list_user_memories())
    assert router._forget_only("忘記我的車牌", "c-forget") is None          # nothing left: the normal path
    assert "不需要再呼叫工具刪" in router._memory_kept_note({"forgotten": 1, "stored": []})
