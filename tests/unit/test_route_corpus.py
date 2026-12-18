"""Real-sentence regression corpus for the routes that decide a turn BEFORE the model.

Every sentence here was misrouted once (or is the plain command a route exists for).
A fixed route may claim only what it is for; a sentence that asks for something more
or something else belongs to the agent loop. Add a sentence whenever a misroute is
found - never patch a rule without its sentence landing here.
"""

from __future__ import annotations

import pytest

import re

from app.agent import (api_budget, claim_gate, confirmation_resolver, direct_local_tasks, image_assets,
                       interrupt_intent, media_control, product_update_intent, publish_intent, routine_intent,
                       skill_inventory_intent, task_complexity, voice_control_intent)
from app.agent import goal_status_intent, release_status_intent, router_style
from app.agent import weather_direct
from app.agent.skills import flow_command
from app.agent import user_memory
from app.browser import window_mode
from app.desktop import demonstration

# (sentence, routes that must NOT claim it)
MUST_NOT = [
    # 2026-10-21: questions about what documents SAY, and indexing, belong to docs_search.
    ("從我桌面的合約資料夾裡找出押金是多少", ["local_find"]),
    ("幫我把文件資料夾建索引，以後我問什麼你就從裡面找", ["local_find", "file_browse"]),
    ("幫我把 C:\\Users\\me\\Desktop\\家裡文件 這個資料夾建索引，以後我問家裡的事你就從裡面找",
     ["local_find", "file_browse"]),
    ("桌面的合約資料夾裡押金是多少", ["file_browse"]),
    ("在下載資料夾找我的保單，理賠電話是多少", ["local_find"]),
    # Live, 2026-10-20: answered 「已經為你播放…的第一支影片」 with YouTube results.
    ("幫我看這支影片在說什麼，給我逐字稿：C:\\Users\\example\\Desktop\\範例影片\\0027_D.MP4", ["youtube_play"]),
    ("幫我看一下這支影片，剪成30秒短影音", ["youtube_play"]),
    ("把這支影片翻成英文字幕", ["youtube_play"]),
    # Live, 2026-11-14: a search for 「是誰音樂」 was played over the song asked about.
    ("這首是誰的音樂", ["youtube_play"]),
    ("現在播的是什麼歌", ["youtube_play"]),
    ("先暫停，然後把那個 YouTube 分頁關掉", ["bare_stop"]),
    # Owner, 2026-10-14: both were answered with six headlines.
    ("幫我打開youtube 我要看最新房地產新聞", ["news_list"]),
    ("我想發文 fb 關於最新的房地產新聞 幫我發文", ["news_list"]),
    ("把今天的科技新聞寫成一篇貼文", ["news_list"]),
    ("本機電音量沒有打開", ["local_open"]),
    ("先暫停一下，我去倒杯水", ["bare_stop"]),
    ("等一下去現場看一下它有沒有那個線啊", ["bare_stop"]),
    ("告訴我我最新一則貼文寫了什麼", ["draft"]),
    ("我昨天的貼文內容是什麼", ["draft"]),
    ("把上傳資料夾裡的 talk_test.mp4 剪成短影音，要加重點大字和插圖", ["image"]),
    ("這支影片變清楚一點", ["image_edit"]),
    ("影片裡的插圖換成貓", ["image"]),
    ("把三個月的營收做成圖表", ["image"]),
    ("幫我把簡報第二頁加一張圖", ["image"]),
    ("把音樂關掉，直接把音樂頁面關掉", ["media"]),
    ("播一首歌，換一首歌", ["media"]),
    ("關掉音樂然後幫我查天氣", ["media"]),
    ("不要把音樂關掉", ["media"]),
    ("明天有什麼提醒嗎？", ["routine_create"]),
    ("提醒功能怎麼用", ["routine_create"]),
    ("幫我記住我老婆生日是 3 月 15 日", ["routine_create"]),
    ("如果明天會下雨就提醒我帶傘", ["routine_create"]),
    ("幫我做一份每月預算表 Excel", ["routine_create"]),
    ("幫我寫一份停水通知", ["bare_stop"]),
    ("停車場在哪裡", ["bare_stop"]),
    # Two requests in one sentence go to the model, which can do both.
    ("播周杰倫的稻香，然後提醒我十點睡覺", ["fixed"]),
    ("提醒我三點開會，然後幫我把簡報寄給王經理", ["fixed"]),
    ("幫我打開台電官網，查一下明天有沒有停電", ["fixed", "site"]),
    ("幫我找台中評價好的牙醫，然後幫我打電話預約", ["fixed"]),
    ("三個月營收120、150、130萬，算平均後做成 Excel 給我", ["fixed"]),
    ("台積電那則新聞講什麼？順便幫我轉寄給老闆", ["fixed"]),
    # Words that name something else.
    ("幫我查賴清德最新的消息", ["line_read"]),
    ("報稅 deadline 有沒有延後", ["line_read"]),
    ("幫我回顧一下這週 online 課程的重點", ["line_reply"]),
    ("我在新聞看到油價要漲，幫我查是不是真的", ["read_screen"]),
    ("幫我看一下 Windows 系統更新狀態", ["status"]),
    ("打開 591 會員中心", ["site"]),
    ("打開台電官網", ["site"]),
    ("幫我下載一個修圖軟體", ["product_update"]),
    ("查一下LINE有沒有更新", ["product_update"]),
    # 小言's own folders carry its name; 下載 is also the Downloads folder (2026-10-17).
    ("把桌面剪影片資料夾的 04.mp4 剪成直式短影音，存到下載的小言作品資料夾", ["product_update"]),
    ("幫我做一支介紹珍珠奶茶的短影片，存到小言作品", ["product_update"]),
    ("把下載資料夾裡小言做的影片打開", ["product_update"]),
    ("音樂裡的小言配樂資料夾有更新嗎", ["product_update"]),
    # Website examples that were misrouted (2026-10-18).
    ("幫我寫一段跟主管請明天病假的 LINE 訊息，語氣客氣", ["line_read"]),
    ("找出圖片資料夾裡重複的照片", ["image"]),
    ("把圖片資料夾的照片按日期分類", ["image"]),
    ("你幫我算一下去日本五天的費用大概多少錢", ["api_budget"]),
    ("這個職缺會需要什麼能力？幫我寫一份徵才文", ["skill_list"]),
    ("把 YouTube 暫停，聲音關掉", ["voice"]),
    ("可以幫我查一下明天台北天氣嗎？", ["confirm_hold"]),
    ("好市多今天在不在營業？", ["hearing"]),
    ("幫我寫一封信給老師說晚安", ["greeting"]),
    ("你在嗎？幫我訂明天的高鐵票", ["hearing"]),
    ("這段 API 回傳到前端要怎麼處理", ["window_mode"]),
    ("這段不用顯示在報告裡", ["window_mode"]),
    ("幫我分析這篇文章的重點", ["style_learning"]),
    ("幫我記錄一下我平常每天的開銷", ["style_learning"]),
    ("這份合約可以正式簽了嗎？", ["release_status"]),
    ("幫我整理專案整體進度寫成週報", ["goal_status"]),
    ("然後打開FB，打開FB", []),
    ("查詢台灣 AI 工具，列出 2 個結果", []),
    # A question about a publication is not an order to publish.
    ("幫我查新 iPhone 什麼時候發布", ["publish"]),
    ("這篇文章發布在哪個網站", ["publish"]),
    ("文章什麼時候發布的", ["publish"]),
    ("這篇可以發布了嗎", ["publish"]),
    ("改得口語一點，先不要發", ["bare_stop", "abort_publish"]),
    ("專案路線圖整理成表格", ["image"]),
    ("幫我畫公司的組織圖", ["image"]),
    ("先別管那篇，幫我寫一封道歉信", ["confirm_hold"]),
    ("你看我操作有沒有哪裡錯？", ["demo"]),
    ("幫我把取消訂閱的流程寫下來", ["flow"]),
    ("取消訂閱的流程是什麼", ["flow"]),
    ("幫我整理退貨的流程", ["flow"]),
    ("記住我的信用卡帳單每月15號繳", ["secret"]),
    ("幫我記住金融卡下週要去銀行換新", ["secret"]),
    ("高雄天氣和空氣品質", ["weather_place"]),
    ("明天台北要穿外套嗎", ["weather_place"]),
]

# (sentence, the route that must claim it)
MUST = [
    ("幫我找桌面的報價單.xlsx", "local_find"),
    ("找出我的履歷", "local_find"),
    ("播放周杰倫的稻香", "youtube_play"),
    ("幫我看周杰倫的MV", "youtube_play"),
    ("播放有中文字幕的 TED 演講", "youtube_play"),
    ("停", "bare_stop"),
    ("先暫停一下", "bare_stop"),
    ("算了吧", "bare_stop"),
    ("把音樂關掉", "media"),
    ("換一首歌", "media"),
    ("幫我畫一張貓的插畫", "image"),
    ("幫我寫一篇臉書貼文介紹新房子", "draft"),
    ("每天早上八點提醒我吃藥", "routine_create"),
    ("把這張照片變清楚", "image_edit"),
    ("幫我看一下 LINE 有沒有新訊息", "line_read"),
    ("你現在看到什麼", "read_screen"),
    ("小言的系統狀態正常嗎", "status"),
    ("打開官網", "site"),
    ("打開小言官網", "site"),
    ("更新小言", "product_update"),
    ("幫我下載最新版小言", "product_update"),
    ("幫我做一張中秋節活動海報", "image"),
    ("幫我看 LINE 有沒有新訊息", "line_read"),
    ("我的 API 還剩多少", "api_budget"),
    ("你會哪些技能", "skill_list"),
    ("把你的聲音關掉", "voice"),
    ("可以", "confirm_hold"),
    ("你在嗎", "hearing"),
    ("小言，早安", "greeting"),
    ("把音樂關掉", "fixed"),
    ("然後打開FB，打開FB", "fixed"),              # one request heard twice
    ("幫我打開桌面的 Word", "fixed"),              # opening the program, not making a file
    ("查詢台灣 AI 工具，列出 2 個結果", "fixed"),   # how to answer, not a second request
    ("用前端", "window_mode"),
    ("我要看著你操作瀏覽器", "window_mode"),
    ("學習我的發文風格", "style_learning"),
    ("小言可以正式上線了嗎", "release_status"),
    ("小言目前完成到哪", "goal_status"),
    ("幫我把這篇發布到臉書", "publish"),
    ("把這篇貼文公開", "publish"),
    ("先不要發", "abort_publish"),
    ("幫我畫一張貓在窗邊的插畫", "image"),
    ("可以", "confirm_hold"),
    ("那篇再等等", "confirm_hold"),
    ("看我做一次", "demo"),
    ("有哪些流程", "flow"),
    ("跑流程", "flow"),
    ("幫我記住密碼是 abc123", "secret"),
    ("記住我的 PIN 是 1234", "secret"),
    ("記住我的卡號 4111111111111111", "secret"),
    ("高雄明天天氣", "weather_place"),
    # A change beside the hold rewrites the draft and withdraws the publish.
    ("改得口語一點，先不要發", "revise_and_hold"),
    ("把標題改短，先別發", "revise_and_hold"),
    ("今天有什麼房地產新聞", "news_list"),
    ("打開電腦裡的成交報表", "local_open"),
    ("幫我找10則科技新聞", "news_list"),
]


def _claims(route: str, text: str) -> bool:
    if route == "youtube_play":
        from app.agent.skills import youtube_play

        return youtube_play.build_target(text) is not None
    if route == "bare_stop":
        return bool(interrupt_intent.classify(text).get("is_interrupt")) and interrupt_intent.is_bare_command(text)
    if route == "draft":
        return publish_intent.classify(text).get("level") in ("draft_content", "fill_editor",
                                                              "preview_before_publish", "publish_content")
    if route == "image":
        return image_assets.wants_image(text)
    if route == "image_edit":
        return image_assets.wants_image_edit(text)
    if route == "media":
        return media_control.parse(text) is not None
    if route == "routine_create":
        return str(routine_intent.classify(text).get("kind") or "").startswith("create")
    if route == "fixed":
        return claim_gate.may_claim(text)
    if route == "line_read":
        return direct_local_tasks.asks_to_read_line(text)
    if route == "line_reply":
        return bool(direct_local_tasks._LINE_REPLY_INTENT_RE.search(text))
    if route == "read_screen":
        return bool(direct_local_tasks._READ_SCREEN_RE.search(text))
    if route == "status":
        return bool(direct_local_tasks._XIAOYAN_STATUS_RE.search(text))
    if route == "site":
        m = direct_local_tasks._OPEN_RE.search(text)
        return bool(m and "twfzai" in direct_local_tasks._candidate_url(m.group(1).strip()))
    if route == "product_update":
        return product_update_intent.classify(text) is not None
    if route == "api_budget":
        return api_budget.asks_about_budget(text)
    if route == "skill_list":
        return skill_inventory_intent.is_list_request(text)
    if route == "voice":
        return (voice_control_intent.classify(text) or voice_control_intent.find_clause(text)[0]) is not None
    if route == "confirm_hold":
        return confirmation_resolver.touches_the_decision(text)
    if route == "hearing":
        return bool(task_complexity._HEARING_RE.search(re.sub(r"\s", "", text)))
    if route == "greeting":
        return bool(task_complexity._GREETING_RE.search(text))
    if route == "window_mode":
        return window_mode.detect_command(text) is not None
    if route == "style_learning":
        return router_style._looks_like_style_learning_request(text)
    if route == "release_status":
        return release_status_intent.is_release_status_question(text)
    if route == "goal_status":
        return goal_status_intent.is_goal_status_question(text)
    if route == "publish":
        return bool(publish_intent.classify(text).get("publish_authorized"))
    if route == "abort_publish":
        return interrupt_intent.classify(text).get("scope") == "publish"
    if route == "revise_and_hold":
        r = publish_intent.classify(text)
        return (r["level"] == publish_intent.DRAFT_CONTENT and "show_preview" in r["requested_actions"]
                and bool((r["publish_authorization"] or {}).get("revoke")))
    if route == "demo":
        return demonstration.asks_to_start(text)
    if route == "local_open":
        from app.agent import local_file_intent

        return local_file_intent.names_a_local_open(text)
    if route == "file_browse":
        from app.agent.skills import file_browse

        return file_browse._eligible(text, {})
    if route == "local_find":
        from app.agent import local_file_intent

        return local_file_intent.parse(text).matched
    if route == "news_list":
        from app.agent import freshness, router_news

        return (not router_news.asks_for_more_than_a_list(text)
                and freshness.classify(text, None).get("kind") == "news")
    if route == "flow":
        return flow_command._eligible(text, {})
    if route == "secret":
        return user_memory.is_secret_store_request(text)
    if route == "weather_place":
        loc = weather_direct._location(text)
        return bool(loc) and not weather_direct._ALSO_ASKS_RE.search(loc)
    raise AssertionError(route)


@pytest.mark.parametrize("text, routes", MUST_NOT)
def test_a_route_does_not_claim_what_it_is_not_for(text, routes):
    for route in routes:
        assert not _claims(route, text), f"{route} claimed: {text}"


@pytest.mark.parametrize("text, route", MUST)
def test_a_route_still_claims_its_own_command(text, route):
    assert _claims(route, text), f"{route} missed: {text}"


def test_a_short_repeat_continues_the_request_before_it():
    """Owner, 2026-10-14: 「我想發文 fb 關於最新的房地產新聞 幫我發文」 then 「幫我發文」
    was asked 「這件事要對什麼做？」."""
    from app.agent import understanding

    history = [{"role": "user", "content": "我想發文 fb 關於最新的房地產新聞 幫我發文"},
               {"role": "assistant", "content": "幫你找到 6 則最新「房地產」新聞"},
               {"role": "user", "content": "幫我發文"}]
    u = understanding.understand("幫我發文", {"history": history})
    assert not u.get("clarification_required"), u.get("clarify_question")
    assert "房地產" in (u.get("normalized_request") or "")
    alone = understanding.understand("幫我發文", {"history": []})
    assert alone.get("clarification_required")                 # nothing earlier: still asks


def test_naming_youtube_after_a_news_list_is_not_opening_the_list(monkeypatch):
    """Owner, 2026-10-14: after a news list, 「幫我打開 youtube 我要看最新房地產新聞」 opened
    three of the listed web articles."""
    from app.agent import router_news, router_state

    router_state.LAST_CANDIDATES["c-yt"] = [{"title": "房市新聞一", "url": "https://example.com/1"},
                                            {"title": "房市新聞二", "url": "https://example.com/2"}]
    opened = []
    monkeypatch.setattr("app.tools.registry.dispatch", lambda *a, **k: opened.append(a))
    for text in ("幫我打開 youtube 我要看最新房地產新聞", "幫我打開youtube 我要看最新房地產新聞"):
        assert router_news._resolve_open_list_reference("c-yt", text) is None
        assert router_news._resolve_list_reference("c-yt", text) is None
    assert opened == []
    # Still: pointing at the list opens it.
    assert router_news._points_at_the_list("幫我打開剛剛那些新聞")
    router_state.LAST_CANDIDATES.pop("c-yt", None)


@pytest.mark.parametrize("text, own", [
    ("把上傳資料夾裡的 talk_test.mp4 剪成抖音那種高流量短影音，配動感音樂，另外也給我一份橫的 YouTube 版本跟封面", False),
    ("Python 最新版本是多少", False),
    ("你現在是什麼版本", True),
    ("檢查更新", True),
    ("小言是最新版本嗎", True),
])
def test_a_version_word_is_about_xiaoyan_only_when_it_says_so(text, own):
    """The owner's own sentences (replayed from the installed app, 2026-10-14): a video
    edit asking for a 「YouTube 版本」 was labelled a question about 小言's version."""
    from app.agent import task_complexity

    d = task_complexity.classify(text)
    assert (d.owner == "product_control") is own, (text, d)


@pytest.mark.parametrize("earlier, short", [
    ("幫我寫一篇關於台灣房市的臉書貼文草稿", "幫我寫"),
    ("幫我查明天台北的天氣", "幫我查"),
])
def test_a_short_repeat_is_not_asked_what_to_act_on(earlier, short):
    """Routing review, 2026-10-14: the quick 「要寫什麼？／要查什麼？」 checks ran before the
    earlier request was looked at."""
    from app.agent import understanding

    history = [{"role": "user", "content": earlier}, {"role": "assistant", "content": "好"}]
    assert understanding._earlier_request_with_object(short, history) == earlier


def test_the_actions_own_verb_answers_its_confirmation():
    """「上傳吧」 to a waiting upload is a yes; it used to cancel the upload as a new task."""
    from app.agent import confirmation_resolver as c

    upload = "上傳「剪好的影片.mp4」到 YouTube（私人）"
    install = "在這台電腦安裝 VLC，來源 winget"
    delete = "把「報價單.xlsx」移到資源回收筒"
    for reply, summary in [("好，上傳", upload), ("上傳吧", upload), ("裝吧", install),
                           ("可以裝", install), ("就這樣做", delete), ("對，就是這個", upload)]:
        assert c.reply_kind(reply, summary) == c.YES, reply
    # a verb that is not the waiting action, or a negation, is never a yes
    for reply, summary in [("上傳吧", delete), ("不要上傳", upload), ("先不要裝", install)]:
        assert c.reply_kind(reply, summary) != c.YES, reply


def test_two_requests_split_by_a_space_are_two():
    from app.agent import claim_gate

    assert not claim_gate.may_claim("播周杰倫的稻香 提醒我十點睡覺")
    assert not claim_gate.may_claim("打開台電官網 查明天有沒有停電")
    assert claim_gate.may_claim("幫我打開 youtube 我要看最新房地產新聞")


def test_the_media_keys_route_is_gated_like_the_others():
    import inspect

    from app.agent import router

    src = inspect.getsource(router)
    assert "(database.get_setting(\"user_title\", \"\") or \"\").strip()) if _fixed_ok else None" in src


def test_complete_sentences_are_not_asked_if_unfinished():
    from app.agent import vague_request as v

    for t in ["幫我算35、42、50的總和", "幫我查明天的風向", "幫我在蝦皮找一條棉被",
              "幫我查這首歌是誰唱的", "幫我找這張照片是在哪裡拍的", "幫我查一下這是真的還是假的",
              "報價單幫我寫一份", "會議紀錄幫我做一份", "再播一次", "幫我再算一次", "幫我播一首輕快的",
              "在我的雲端硬碟找有「報價」的檔案，告訴我找到幾個", "這週有幾個",
              # Installed log, 2026-10-19: asked 「你好像還沒打完？」.
              "幫我打開YOUTUBE 我想聽歌 流行的", "幫我找房子，便宜的", "播音樂 輕快的"]:
        assert not v.unfinished(t), t
    for t in ["幫我把桌面的", "幫我寫一封", "查台北的", "幫我寄給", "幫我把", "如果明天，", "幫我整理一份"]:
        assert v.unfinished(t), t


def test_a_reminder_for_someone_else_is_not_booked_for_the_owner():
    from app.agent import routine_intent as r

    assert r.classify("幫我傳LINE給老婆提醒她明天早上八點帶孩子去打疫苗")["kind"] is None
    assert r.classify("提醒大家明天準時出席")["kind"] is None
    assert r.classify("提醒我明天早上八點帶孩子去打疫苗")["kind"] == "create_once"
    assert r.classify("每天早上八點提醒我吃藥")["kind"] == "create_daily"


def test_wait_with_something_after_it_is_not_a_pause():
    from app.agent import interrupt_intent as i

    assert i.classify("等等")["kind"] == "pause"
    assert i.classify("等一下喔")["kind"] == "pause"
    assert i.classify("等等，是楊梅不是台北")["kind"] == "correct"
    assert i.classify("等一下要下雨嗎")["kind"] != "pause"


def test_thanks_while_it_works_does_not_restart_the_task():
    from app.agent import interrupt_controller as ic

    for t in ["謝謝你", "太棒了", "好快喔", "OK啦", "嗯好", "讚喔", "了解了"]:
        assert not ic.is_new_task_command(t), t
    for t in ["台北天氣", "截圖", "把結果寄給我", "好，謝謝，幫我順便存成Excel"]:
        assert ic.is_new_task_command(t), t


def test_remember_and_remind_is_not_only_remembering():
    from app.agent import user_memory as m

    assert not m.is_pure_remember("記住我老婆生日是三月十五日，到時候提醒我")
    assert m.is_pure_remember("記住我老婆生日是三月十五日")


def test_a_skill_draft_lapses(monkeypatch):
    import time

    from app.agent.skills import teach_skill as t

    t._PENDING["c-old"] = {"at": time.time() - 3600, "candidate_dir": "x", "name": "n"}
    assert t._fresh_pending("c-old") is None and "c-old" not in t._PENDING


def test_a_skill_that_says_it_finishes_its_reply_really_does():
    """A skill marked executor_finishes must save and dress its own reply; flow_command
    claimed to and did neither, so 「我有哪些流程」 showed an empty bubble."""
    import time

    from app.agent import router

    env = router.handle_chat("我有哪些流程？", f"t-flow-{time.time()}")
    assert env.get("display_text"), env


# ---- where, then what (installed log, 2026-11-11) ---------------------------------------
# 「打開YouTube，播放音樂」 was two requests, so no quick route took it: the model opened a
# video by an address of its own and spent 20 s checking it.

@pytest.mark.parametrize("text,one", [
    ("打開YouTube，播放音樂", True),
    ("幫我開YouTube，放一首周杰倫的歌", True),
    ("打開 YouTube，我想聽輕音樂", True),
    ("打開YouTube，播放音樂，把那個音量調小一點", False),     # and something else to change
    ("打開YouTube，然後提醒我十點睡覺", False),
    ("打開台電官網，查一下明天有沒有停電", False),            # open + look up: the model does both
    ("播周杰倫的稻香，音量調小", False),
    ("聲音太大了，再調小一點好了", True),                     # what is the matter, then the request
])
def test_opening_the_player_and_playing_there_is_one_request(text, one):
    from app.agent import claim_gate

    assert claim_gate.may_claim(text) is one


def test_the_song_asked_for_after_the_comma_is_the_one_searched():
    from app.agent.skills import youtube_play

    assert youtube_play.build_target("幫我開YouTube，放一首周杰倫的歌")["query"] == "周杰倫"
    assert youtube_play.build_target("打開YouTube，播放音樂")["query"] == "音樂"
