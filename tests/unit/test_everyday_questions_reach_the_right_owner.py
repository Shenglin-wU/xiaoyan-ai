"""A sweep of fresh everyday instructions through the real turn path (real Gemini,
fake tools) found each of these answered by the wrong owner."""
from __future__ import annotations

from app.agent import brain_selector, data_analysis, direct_local_tasks, document_output
from app.agent.skills import read_webpage


# ── 「今天幾號星期幾」 answered 「明天是 9 月 26 日星期六」 plus weekend exhibitions ──
def test_date_and_weekday_asked_together_are_answered_locally():
    for text in ("今天幾號星期幾", "今天是星期幾？", "今天幾月幾號，星期幾", "今天禮拜幾啊", "今天是週幾"):
        out = direct_local_tasks._time_or_date(text)
        assert out and out["meta"]["reason"] == "direct_date", text
        assert "星期" in out["friendly_message"]


def test_a_date_inside_a_longer_request_is_not_answered_as_the_date():
    assert direct_local_tasks._time_or_date("今天幾號要繳費") is None


# ── 「1200 元打 85 折」 took five rounds: there was no calculator ──────────────
def test_single_expressions_are_evaluated():
    ev = data_analysis.evaluate_expression
    assert ev("1200*0.85") == 1020.0
    assert ev("1,200 × 0.85") == 1020.0
    assert ev("（350＋420）÷2") == 385.0
    assert ev("3萬*12") == 360000.0
    assert ev("15%*2000") == 300.0
    assert ev("-5+3") == -2.0


def test_what_is_not_arithmetic_is_refused_without_eval():
    ev = data_analysis.evaluate_expression
    for bad in ("__import__('os')", "9**9**9", "1/0", "abc", "", "2,3"):
        assert ev(bad) is None, bad


# ── 「這個網址安全嗎 https://bit.ly/…」 was fetched and answered 「連不上」 ───────
def test_asking_if_a_link_is_safe_does_not_read_the_link():
    assert not read_webpage._eligible("這個網址安全嗎 https://bit.ly/3xYzAb")
    assert not read_webpage._eligible("這個連結是不是詐騙 https://bit.ly/3xYzAb")
    assert read_webpage._eligible("幫我看這個網址在講什麼 https://example.com/news")


# ── 「把 report.docx 轉成 PDF」 was told 「請貼上內容」 ───────────────────────────
def test_a_named_source_file_is_not_exported_from_the_conversation():
    assert document_output._names_a_source_file("幫我把 report.docx 轉成 PDF")
    assert document_output._names_a_source_file("把桌面的 報價單.xlsx 轉成 pdf")
    assert document_output.maybe_handle("幫我把 report.docx 轉成 PDF", "c-none") is None


def test_an_output_file_name_after_the_verb_is_still_an_export():
    assert not document_output._names_a_source_file("把剛剛的整理成 PDF，檔名 夜市.pdf")
    assert not document_output._names_a_source_file("幫我整理成PDF存桌面")


# ── three everyday requests went to the reasoning model (9-17 s) ───────────────
def _tier(text):
    return brain_selector.decide(text)["tier"]


def test_short_messages_tips_and_how_tos_stay_on_flash():
    for text in ("幫我寫一封 email 跟客戶說貨會晚兩天到",
                 "幫我寫一封正式的道歉信給客戶",
                 "這個月電費好像很貴，有什麼省電的方法",
                 "教我用 Excel 做樞紐分析"):
        assert _tier(text) == brain_selector.FAST, text


def test_real_decisions_analysis_and_long_writing_keep_pro():
    for text in ("我該不該換工作", "現在適合買股票嗎", "幫我分析這份報表",
                 "幫我寫一份年度報告", "有哪些平台適合賣二手衣，比較優缺點",
                 "幫我規劃三天兩夜的行程"):
        assert _tier(text) == brain_selector.REASONING, text


def test_the_rule_table_did_not_grow():
    assert len(brain_selector.DEFAULT_PRO_RULES) == brain_selector.RULE_CAP["pro"]
    assert len(brain_selector.DEFAULT_FLASH_RULES) == brain_selector.RULE_CAP["flash"]


# ── second sweep ───────────────────────────────────────────────────────────────
def test_adding_numbers_up_is_answered_locally_with_just_the_total():
    """「加起來」 was not a calculation cue: three model rounds for one sum."""
    from app.agent import task_complexity
    from app.agent.skills import calculate

    text = "幫我把 1200、850、2300 加起來"
    assert task_complexity.classify(text).reason == "local_calculation"
    reply = calculate.run(text, "c-sum")["friendly_message"]
    assert "總共 4350" in reply and "平均" not in reply
    both = calculate.run("35 42 50 的總和跟平均", "c-sum")["friendly_message"]
    assert "總和 127" in both and "平均" in both


def test_statistics_report_the_sum_too():
    assert data_analysis.analyze(["1200", "850", "2300"])["sum"] == 4350


def test_a_few_short_creative_lines_stay_on_flash():
    assert _tier("幫我想三個 IG 貼文標題，主題是咖啡店開幕") == brain_selector.FAST
    assert _tier("幫我想三個朗朗上口的品牌名稱") == brain_selector.REASONING
    assert _tier("幫我設計一套品牌識別系統") == brain_selector.REASONING


# ── third sweep ────────────────────────────────────────────────────────────────
from app.agent import routine_intent, understanding  # noqa: E402


def test_a_to_do_list_with_a_dentist_booking_is_not_a_scheduled_post():
    """預約牙醫 made a to-do list schedule_content: 42 s driving the browser, ending
    「文章還在準備中，還沒有發布」."""
    u = understanding.understand("幫我把今天的待辦整理一下：繳電費、回客戶信、買牛奶、預約牙醫", {})
    assert u["intent"] != "schedule_content" and "fill_editor" not in u["requested_actions"]
    for text in ("幫我把這篇貼文排程到明天早上九點", "定時發布這篇文章到 IG", "排程明天早上發"):
        assert understanding.understand(text, {})["intent"] == "schedule_content", text


def test_a_bit_shorter_is_not_one_oclock():
    """「幫我記住：以後回答我短一點」 was booked as a reminder at 01:00."""
    assert routine_intent.classify("幫我記住：以後回答我短一點")["kind"] is None
    assert routine_intent.classify("提醒我喝水，快一點").get("time_local") is None
    assert routine_intent.classify("晚一點提醒我回電話").get("time_local") is None
    assert routine_intent.classify("提醒我下午一點開會")["time_local"] == "13:00"
    assert routine_intent.classify("明天凌晨一點提醒我關冷氣")["title"] == "關冷氣"


def test_tonight_at_eight_is_in_the_evening():
    """「今晚八點提醒我倒垃圾」 was booked for 08:00. Judged at a fixed afternoon: run
    after 20:00 the real clock makes 今晚八點 a time already past."""
    from datetime import datetime, timedelta, timezone

    from app.agent import one_off_time

    afternoon = datetime(2026, 10, 4, 13, 0, tzinfo=timezone(timedelta(hours=8)))
    for text, hour in (("今晚八點提醒我倒垃圾", 20), ("明晚七點提醒我訂位", 19),
                       ("傍晚六點提醒我遛狗", 18), ("今晚十二點提醒我關燈", 0)):
        assert one_off_time.resolve(text, now=afternoon)["at"].hour == hour, text


def test_a_job_before_the_reminder_goes_to_the_loop():
    r = routine_intent.classify("查一下明天天氣，然後提醒我早上七點帶傘")
    assert r["kind"] is None and r["reason"] == "compound_request"
    assert routine_intent.classify("明天早上七點提醒我帶傘")["kind"] == "create_once"


def test_struck_through_items_are_said_not_drawn():
    from app.agent import response_formatter as rf

    assert rf._strip_inline_md("~~3. 買牛奶~~ (已完成)") == "3. 買牛奶 (已完成)"
    assert rf._strip_inline_md("~~買牛奶~~") == "買牛奶（已劃掉）"
    assert "~" not in rf._strip_inline_md("~~繳電費~~、~~回信~~")


def test_designing_something_keeps_pro_and_a_designer_does_not():
    assert _tier("幫我寫一段自我介紹，我是做室內設計的") == brain_selector.FAST
    assert _tier("幫我設計一套品牌識別系統") == brain_selector.REASONING
    assert _tier("幫我設計 LOGO") == brain_selector.REASONING


def test_saying_it_is_kept_in_mind_is_a_memory_claim():
    """The reply said 「記在我的腦海裡囉」 and nothing was stored; the check did not see it."""
    from app.agent import user_memory

    assert user_memory.claims_memory_change("我已經把你「做室內設計」這件事記在我的腦海裡囉。")
    assert user_memory.claims_memory_change("已經存進我的記憶了")
    assert not user_memory.claims_memory_change("幫你準備了兩個版本。")


# ── review of the sweeps' own fixes ────────────────────────────────────────────
def test_the_degree_word_rule_only_touches_yi_dian():
    """快三點 is almost three; the first version of the rule excluded any hour after 快/多."""
    ex = routine_intent._HOUR_RE.search
    assert ex("快三點了提醒我").group(2) == "三"
    assert ex("差不多兩點提醒我").group(2) == "兩"
    assert ex("回答我短一點") is None and ex("晚一點提醒我") is None


def test_asking_to_read_a_link_still_reads_it():
    assert read_webpage._eligible("幫我看看這個連結在講什麼 https://news.example.com/a")
    assert not read_webpage._eligible("這個連結可以點嗎 https://bit.ly/3xYzAb")


def test_an_absurd_expression_is_refused_not_raised():
    assert data_analysis.evaluate_expression("(" * 5000 + "1" + ")" * 5000) is None
    assert data_analysis.evaluate_expression("1+" * 400 + "1") is None


# ── round 4: reminders people say every day ────────────────────────────────────
def test_a_bare_hour_is_the_next_one_on_the_twelve_hour_clock():
    """「三點提醒我收衣服」 said at 13:16 was booked for 03:00 the next morning."""
    from datetime import datetime, timedelta, timezone

    from app.agent import one_off_time

    tz = timezone(timedelta(hours=8))
    afternoon = datetime(2026, 9, 26, 13, 16, tzinfo=tz)
    night = datetime(2026, 9, 26, 22, 30, tzinfo=tz)

    def at(text, now):
        return one_off_time.resolve(text, now=now)["at"].strftime("%d %H:%M")

    assert at("三點提醒我收衣服", afternoon) == "26 15:00"
    assert at("快三點了提醒我收衣服", afternoon) == "26 15:00"
    assert at("七點叫我起床", night) == "27 07:00"
    assert at("明天三點提醒我開會", afternoon) == "27 15:00"
    assert at("明天九點提醒我", afternoon) == "27 09:00"
    assert at("凌晨三點提醒我", afternoon) == "27 03:00"
    assert at("15:30 提醒我", afternoon) == "26 15:30"
    late_afternoon = datetime(2026, 9, 26, 15, 40, tzinfo=tz)
    assert at("三點提醒我收衣服", late_afternoon) == "27 15:00"     # not 03:00
    assert at("兩點提醒我", night) == "27 14:00"


def test_call_me_at_a_time_is_a_reminder_and_call_me_a_name_is_not():
    for text in ("明早七點叫我起床", "十分鐘後叫我", "七點叫我起床"):
        assert routine_intent.classify(text)["kind"] == "create_once", text
    for text in ("以後叫我老闆", "你可以叫我小明"):
        assert routine_intent.classify(text)["kind"] is None, text


def test_the_stored_time_is_the_booked_time():
    r = routine_intent.classify("半小時後提醒我關火")
    assert r["time_local"] == r["run_at"].strftime("%H:%M")


def test_lunar_dates_are_answered_from_the_table():
    """「今天是農曆幾號」 took four web searches and 11 s."""
    from datetime import date

    from app.agent import lunar_calendar

    assert lunar_calendar.describe(date(2026, 9, 25)) == "農曆八月十五"
    assert lunar_calendar.describe(date(2025, 7, 25)) == "農曆閏六月初一"
    assert lunar_calendar.festival("春節", 2026) == date(2026, 2, 17)
    assert lunar_calendar.festival("除夕", 2026) == date(2027, 2, 5)
    assert lunar_calendar.describe(date(2019, 6, 1)) == ""        # outside: never a guess
    for text in ("今天是農曆幾號", "中秋節是哪天", "距離過年還有幾天"):
        from app.agent import direct_local_tasks, task_complexity

        assert task_complexity.classify(text).reason == "time_or_date", text
        out = direct_local_tasks._time_or_date(text)
        assert out and out["meta"]["reason"] == "direct_lunar_date", text


def test_a_question_about_a_festival_is_not_a_date_question():
    from app.agent import direct_local_tasks

    assert direct_local_tasks._time_or_date("中秋節要吃什麼") is None
    assert direct_local_tasks._time_or_date("農曆七月是鬼月嗎") is None


def test_a_nested_list_keeps_its_categories_as_headings():
    """「・生活雜事 ・繳電費 ・買牛奶」 - categories came out as to-dos."""
    from app.agent import response_formatter as rf

    text = ("今天的待辦：\n\n* 生活雜事\n    * 繳電費\n    * 買牛奶\n"
            "* 工作與聯絡\n    * 回客戶信\n* 預約牙醫")
    blocks = rf.markdown_to_blocks(text)
    kinds = [(b["type"], b.get("text") or b.get("items")) for b in blocks]
    assert ("heading", "生活雜事") in kinds and ("heading", "工作與聯絡") in kinds
    assert ("list", ["繳電費", "買牛奶"]) in kinds and ("list", ["回客戶信"]) in kinds
    assert ("list", ["預約牙醫"]) in kinds
    flat = rf.markdown_to_blocks("- 一\n- 二\n- 三")
    assert flat == [{"type": "list", "items": ["一", "二", "三"]}]
    wobble = rf.markdown_to_blocks("- 一\n - 二\n- 三")
    assert wobble == [{"type": "list", "items": ["一", "二", "三"]}]


def test_wake_me_at_seven_is_not_a_greeting():
    """「明早七點叫我起床」 was a greeting (起床 with anything before it) and got 「我在」."""
    from app.agent import task_complexity

    for text in ("明早七點叫我起床", "明天七點提醒我起床", "七點叫我起床"):
        assert task_complexity.classify(text).reason != "greeting", text
    for text in ("小言，早安", "起床", "小言起床", "晚安"):
        assert task_complexity.classify(text).reason == "greeting", text


def test_dot_bullets_are_a_list():
    """「【工作】 • 回客戶信 • 寫週報」 came out as one paragraph."""
    from app.agent import response_formatter as rf

    blocks = rf.markdown_to_blocks("【工作】\n• 回客戶信\n• 寫週報\n\n・買牛奶\n・繳電費")
    assert {"type": "list", "items": ["回客戶信", "寫週報"]} in blocks
    assert {"type": "list", "items": ["買牛奶", "繳電費"]} in blocks
    assert rf.markdown_to_blocks("3.5 倍的成長") == [{"type": "paragraph", "text": "3.5 倍的成長"}]


def test_a_wake_up_call_is_titled_by_what_to_do():
    assert routine_intent.classify("明早七點叫我起床")["title"] == "起床"


# ── file sweep ─────────────────────────────────────────────────────────────────
def test_naming_a_listed_file_in_an_edit_is_not_a_pick():
    """After a listing, 「把 報價單.xlsx 的 B2 改成 50000」 was read out, not changed."""
    from app.agent.skills import file_browse

    cands = [{"name": "報價單.xlsx", "path": "C:/x/報價單.xlsx"}, {"name": "notes.txt", "path": "C:/x/notes.txt"}]
    assert file_browse.resolve_selection("把 報價單.xlsx 的 B2 改成 50000", cands) is not None
    assert file_browse.acts_on_it("把 報價單.xlsx 的 B2 改成 50000")
    assert file_browse.acts_on_it("把 notes.txt 改名成 待辦.txt")
    assert not file_browse.acts_on_it("打開第二個")
    assert not file_browse.acts_on_it("報價單.xlsx")


def test_only_a_question_about_the_waiting_action_keeps_it_waiting():
    """「會議紀錄.docx 在講什麼」 was answered 「目前有一個動作等待確認」."""
    from app.agent import router

    for text in ("這是什麼意思", "要確認什麼？", "為什麼要確認", "安全嗎", "可以嗎"):
        assert router._asks_about_the_pending(text), text
    for text in ("會議紀錄.docx 在講什麼", "今天天氣如何", "明天會下雨嗎"):
        assert not router._asks_about_the_pending(text), text


def test_a_question_plainly_about_something_else_replaces_the_pending_action():
    from types import SimpleNamespace

    from app.agent import router, task_complexity

    pending = SimpleNamespace(summary="移到資源回收筒：x.txt")

    def other(text):
        return router._clearly_about_something_else(text, pending, task_complexity.classify(text))

    assert other("會議紀錄.docx 在講什麼") and other("今天天氣如何") and other("現在幾點")
    assert not other("notepad 是什麼") and not other("是不是會公開給所有人？")
    assert not other("x.txt 是什麼")


def test_a_set_aside_action_is_mentioned_once():
    from app.agent import router

    router._SUPERSEDED_NOTE["c-set-aside"] = "修改 報價單.xlsx 的 B2"
    env = {"friendly_message": "會議紀錄在講第四季預算。", "status": "已完成"}
    router._say_what_was_set_aside("c-set-aside", env)
    assert "我先取消了，沒有執行" in env["friendly_message"]
    again = {"friendly_message": "好。"}
    router._say_what_was_set_aside("c-set-aside", again)
    assert again["friendly_message"] == "好。"


def test_an_export_that_names_a_thing_not_in_the_conversation_is_not_an_export():
    """「把會議紀錄轉成 PDF」 exported the previous reply titled 會議紀錄."""
    names = document_output._names_something_not_in_the_conversation
    assert names("把會議紀錄轉成 PDF", "今天台北晴，降雨機率 10%。")
    assert not names("把會議紀錄轉成 PDF", "九月會議紀錄：出席王經理…")
    assert not names("把剛剛查到的整理成 PDF", "台北今天晴。")
    assert not names("把這些整理成 PDF", "台北今天晴。")
    assert not names("幫我整理成PDF存桌面", "台北今天晴。")


def test_no_set_aside_note_beside_a_new_confirmation():
    from app.agent import router

    router._SUPERSEDED_NOTE["c-new-confirm"] = "舊的動作"
    env = {"friendly_message": "要繼續嗎？", "confirmation": {"summary": "新的動作"}}
    router._say_what_was_set_aside("c-new-confirm", env)
    assert "我先取消了" not in env["friendly_message"]
    assert "c-new-confirm" not in router._SUPERSEDED_NOTE


def test_an_opinion_about_tomorrow_keeps_its_tools():
    """「你覺得我明天要穿什麼」 got no tools and said it could not check the weather."""
    from app.agent import task_semantics

    u = understanding.understand("你覺得我明天要穿什麼", {})
    assert not task_semantics.is_pure_conversation(u)
    assert task_semantics.is_pure_conversation(understanding.understand("你覺得我穿藍色好看嗎", {}))


def test_hesitation_sounds_are_dropped_and_words_are_kept():
    from app.agent import spoken_fillers

    s = spoken_fillers.strip
    assert s("嗯 那個 幫我查一下明天台北天氣") == "幫我查一下明天台北天氣"
    assert s("幫我把那個 呃 報告的截止日期記一下 下週五") == "幫我把那個 報告的截止日期記一下 下週五"
    assert s("嗯…算了") == "算了"
    assert s("那個檔案打開") == "那個檔案打開"
    assert s("嗯") == "嗯"
    assert s("um what time is it") == "what time is it"
    assert s("album cover") == "album cover"
    assert routine_intent.classify("幫我把那個報告的截止日期記一下 下週五")["title"].startswith("報告")


# ── calendar arithmetic ────────────────────────────────────────────────────────
def test_weeks_and_months_are_counted_from_monday_and_named_offsets():
    """「下下週三」 was read as 下週三, 「上週五」 as this week's, a bare 週三 as one already past."""
    from datetime import datetime, timedelta, timezone

    from app.agent import one_off_time

    sunday = datetime(2026, 10, 4, 15, 0, tzinfo=timezone(timedelta(hours=8)))

    def day(text):
        found, _ = one_off_time._day_start(text, sunday)
        return found.strftime("%m/%d") if found else None

    assert day("下下週三") == "10/14" and day("下週三") == "10/07"
    assert day("週三") == "10/07" and day("週日") == "10/04"
    assert day("上週五") == "09/25" and day("上上週一") == "09/14"
    assert day("下個月5號") == "11/05" and day("這個月20號") == "10/20"


def test_calendar_questions_are_answered_locally():
    from datetime import date

    from app.agent import direct_local_tasks, task_complexity

    for text in ("下下週三是幾號", "3天後是星期幾", "距離 12/31 還有幾天", "這個月還剩幾天",
                 "今年還剩幾天", "距離聖誕節還有幾天", "母親節是哪天"):
        assert task_complexity.classify(text).reason == "time_or_date", text
        out = direct_local_tasks._time_or_date(text)
        assert out and out["meta"]["reason"] == "direct_calendar", text
    assert direct_local_tasks._time_or_date("報告是幾號交") is None
    from app.agent import calendar_facts

    assert calendar_facts.fixed_holiday("母親節", date(2026, 10, 4)) == date(2027, 5, 9)
    assert calendar_facts.fixed_holiday("聖誕節", date(2026, 10, 4)) == date(2026, 12, 25)


def test_a_chart_a_map_or_a_library_is_not_a_picture():
    from app.agent import image_assets

    for text in ("幫我把這三個月的營收做成圖表", "做一個長條圖", "打開地圖", "附近的圖書館"):
        assert not image_assets.wants_image(text), text
    assert image_assets.wants_image("幫我畫一張貓的圖")


def test_recalling_a_name_is_not_claiming_to_have_stored_it():
    from pathlib import Path

    from app.agent import user_memory

    assert user_memory.is_asking("我叫什麼名字")
    assert not user_memory.is_asking("我叫阿明")
    assert user_memory.claims_memory_change("阿明，你好！我記住你的名字了。")
    assert '.get("user_is_asking")' in Path("app/agent/loop.py").read_text(encoding="utf-8")
    assert 'profile["user_is_asking"]' in Path("app/agent/router.py").read_text(encoding="utf-8")


def test_a_routine_is_stored_without_the_words_that_asked_for_it():
    """The 9 a.m. instruction began 「建立一個工作流」 - a request to make the routine again."""
    r = routine_intent.classify("我要建立一個工作流：每天早上九點查天氣跟新聞給我")
    assert r["kind"] == "create_daily"
    assert "工作流" not in r["instruction"] and "查天氣跟新聞" in r["instruction"]
    assert "工作流" not in r["title"]


# ── quality judge findings ─────────────────────────────────────────────────────
def test_a_period_word_that_names_the_document_is_not_a_schedule():
    """「幫我做一份每月預算表 Excel」 was booked as a recurring job (judge: 1.8/5)."""
    for text in ("幫我做一份每月預算表 Excel", "幫我做一份每週工作報告", "幫我整理每月支出紀錄"):
        assert routine_intent.classify(text)["kind"] is None, text
    assert routine_intent.classify("每天幫我做一份新聞摘要")["kind"] == "create_daily"
    assert routine_intent.classify("每月一號提醒我繳房租")["kind"] == "create_monthly"
    assert routine_intent.classify("每週一早上幫我整理新聞")["kind"] == "create_weekly"


def test_important_news_means_the_headlines_not_the_word():
    """「最近台灣有什麼重大新聞」 searched the keyword 重大 (judge: 1.6/5)."""
    from app.agent import news_research

    assert news_research._feed_url("重大新聞", "重大新聞") == "https://news.google.com/rss" + news_research._GN_TAIL
    assert "/section/topic/NATION" in news_research._feed_url("台灣重大新聞", "台灣重大新聞")
    assert "search?q=" in news_research._feed_url("台積電", "台積電")


def test_a_profile_bio_is_not_a_post_and_the_draft_status_is_said_once():
    """「幫我寫一段 IG 自我介紹」 became a post draft with its status twice (judge: 3.2/5)."""
    u = understanding.understand("幫我寫一段 IG 自我介紹，我開手作甜點店", {})
    assert u.get("content_task_level") is None
    post = understanding.understand("幫我寫一篇 IG 貼文介紹我的甜點店", {})
    assert post.get("content_task_level") is not None

    from app.agent import response_composer as rc

    env = {"friendly_message": "草稿已經整理好了，內容在下方，尚未發布。\n\n內容……", "status": "已完成"}
    out = rc.compose(env, understanding={"content_task_level": "draft_content"})
    assert out["display_text"].count("尚未發布") == 1


def test_sources_are_the_pages_read_or_the_top_three_hits():
    """Every search hit was cited, including a warrant page and a gossip item."""
    from app.agent import response_formatter as rf

    hits = [{"title": f"hit{i}", "url": f"https://site{i}.example/a/{i}", "kind": "found"} for i in range(6)]
    read = {"title": "讀過的那頁", "url": "https://news.example/story/1", "kind": "read"}
    assert [s["label"] for s in rf._normalize_sources(hits + [read])] == ["讀過的那頁"]
    assert len(rf._normalize_sources(hits)) == 3


def test_the_scam_note_agrees_with_what_the_check_found():
    """A check that found a fake-courier signal ended 「沒看到我認得的詐騙特徵」."""
    from app.agent import scam_check

    reply = "這是典型的假包裹詐騙，不要點連結。只要不點就很安全。"
    found = scam_check.soften_safety_claim(reply, signals_found=True)
    assert "沒看到" not in found and "當成詐騙處理" in found
    none = scam_check.soften_safety_claim("看起來是安全的。", signals_found=False)
    assert "沒有在這則訊息裡看到" in none



def test_a_period_word_that_describes_is_not_a_schedule():
    """Both were booked as jobs running by themselves at 09:00 every day."""
    from app.agent import routine_intent as ri

    assert ri.classify("幫我排一個下週一到週五的健身計畫，我每天只有40分鐘")["kind"] is None
    assert ri.classify("幫我做一份家庭每月開銷的 Excel，要有房租、水電、伙食、交通")["kind"] is None
    assert ri.classify("我每天通勤一小時，幫我規劃讀書計畫")["kind"] is None
    # When the period word says when the request happens, it still is a routine.
    assert ri.classify("每天早上八點提醒我吃藥")["kind"] == "create_daily"
    assert ri.classify("提醒我每天晚上十點吃藥")["kind"] == "create_daily"
    assert ri.classify("每天幫我整理新聞")["kind"] == "create_daily"
    assert ri.classify("每週一提醒我開會")["kind"] == "create_weekly"
    assert ri.classify("每個月一號提醒我繳房租")["kind"] == "create_monthly"


def test_a_month_with_no_day_is_not_booked_daily():
    """「每月幫我整理發票」 ran thirty times for every one asked for."""
    from app.agent import routine_intent as ri

    assert ri.classify("每月幫我整理發票") == {"kind": None, "reason": "period_without_a_day"}
    assert ri.classify("每週幫我備份文件")["kind"] is None
    assert ri.classify("每週五幫我備份文件")["kind"] == "create_weekly"
