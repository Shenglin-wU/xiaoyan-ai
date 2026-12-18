"""Posting from the owner's own Chrome (installed log, 2026-10-19): the publish-button
tools answered needs_richer_page_access there, so a post typed into Facebook's
composer stopped at 「還需要你授權」 with nothing to answer; and a stopped post's reply
never showed the post."""

from __future__ import annotations

from app.browser import uia_commit


def _page(*elements, revision=1):
    return {"success": True, "revision": revision, "groups": {"primary_actions": list(elements)}}


BOX = {"ref": "page:0:20", "role": "edit", "name": "在想些什麼？", "value": "週末看房重點整理：交通、生活圈、社區管理都要看"}
POST = {"ref": "page:0:96", "role": "button", "name": "發佈", "bounds": [900, 700, 980, 740]}
CLOSE = {"ref": "page:0:3", "role": "button", "name": "關閉"}


def test_the_publish_button_is_found_by_its_own_name():
    got = uia_commit.find(lambda p: _page(BOX, CLOSE, POST), {})
    assert got["success"] and got["candidates"][0]["name"] == "發佈" and got["candidates"][0]["primary"]
    assert all(c["name"] != "關閉" for c in got["candidates"])
    assert uia_commit.label_of("page:0:96") == "發佈"


def _commit(pages, texts, clicked):
    seq = iter(pages)
    text_seq = iter(texts)
    last = {"page": None, "text": ""}

    def observe(_p):
        last["page"] = next(seq, last["page"])
        return last["page"]

    def page_text():
        last["text"] = next(text_seq, last["text"])
        return last["text"]

    def click(p):
        clicked.append(p)
        return {"success": True, "executed": True}

    return uia_commit.commit(observe=observe, click=click, page_text=page_text,
                             payload={"target_ref": "page:0:96"}, sleep=lambda s: None)


def test_a_post_counts_only_when_the_page_shows_it_went_out():
    uia_commit.find(lambda p: _page(BOX, CLOSE, POST), {})
    clicked = []
    # The button moved to another position in the new read: it is found by its name.
    moved = dict(POST, ref="page:0:97")
    after = _page({"ref": "page:0:5", "role": "button", "name": "建立貼文"})
    out = _commit([_page(BOX, CLOSE, moved), after],
                  ["首頁 動態", "首頁 動態 小言 剛剛 週末看房重點整理：交通、生活圈、社區管理都要看"], clicked)
    assert clicked and clicked[0]["target_ref"] == "page:0:97"
    assert out["success"] and out["verified"]
    assert set(out["verification_evidence"]) >= {"button_changed", "feed_has_content"}


def test_a_press_with_nothing_changing_is_not_a_post():
    uia_commit.find(lambda p: _page(BOX, CLOSE, POST), {})
    out = _commit([_page(BOX, CLOSE, POST)] * 12, ["首頁 動態"] * 20, [])
    assert out["executed"] and not out["verified"] and not out["success"]
    assert out["error_type"] == "publication_unverified"


def test_the_post_still_in_the_box_is_not_the_post_in_the_feed():
    uia_commit.find(lambda p: _page(BOX, CLOSE, POST), {})
    gone_but_kept = _page(dict(BOX, ref="page:0:30"), {"ref": "page:0:31", "role": "button", "name": "下一頁"})
    out = _commit([_page(BOX, CLOSE, POST)] + [gone_but_kept] * 10,
                  ["首頁"] + ["首頁 週末看房重點整理：交通、生活圈、社區管理都要看"] * 20, [])
    assert not out["verified"]


def test_a_second_question_from_the_platform_is_named_not_pressed():
    uia_commit.find(lambda p: _page(BOX, CLOSE, POST), {})
    clicked = []
    ask = {"ref": "page:0:120", "role": "button", "name": "確認發佈"}
    out = _commit([_page(BOX, CLOSE, POST), _page(BOX, CLOSE, POST, ask)], ["首頁", "首頁"], clicked)
    assert out["state"] == "secondary_confirmation_required" and out["secondary"]["name"] == "確認發佈"
    assert len(clicked) == 1


def test_a_composer_that_stays_after_posting_is_a_post_not_a_second_question():
    """M9 live run (2026-11-16): the box empties, the post stands in the feed, 「貼文已分享」
    shows - and the publish button stays where it was, re-numbered by the new read. It
    was taken for a second confirmation question and the post called unverified."""
    uia_commit.find(lambda p: _page(BOX, CLOSE, POST), {})
    clicked = []
    after = _page(dict(BOX, ref="page:0:21", value=""), dict(CLOSE, ref="page:0:4"),
                  dict(POST, ref="page:0:99"), {"ref": "page:0:150", "role": "text", "name": "貼文已分享"},
                  revision=2)
    out = _commit([_page(BOX, CLOSE, POST), after],
                  ["首頁 動態", "首頁 貼文已分享 動態 週末看房重點整理：交通、生活圈、社區管理都要看"], clicked)
    assert out.get("state") != "secondary_confirmation_required"
    assert out["success"] and out["verified"] and len(clicked) == 1
    assert {"feed_has_content", "editor_cleared"} <= set(out["verification_evidence"])


def test_an_earlier_identical_post_on_the_page_is_not_this_ones_proof():
    uia_commit.find(lambda p: _page(BOX, CLOSE, POST), {})
    old = "首頁 週末看房重點整理：交通、生活圈、社區管理都要看"
    out = _commit([_page(BOX, CLOSE, POST)] * 12, [old] * 20, [])
    assert not out["verified"]


def test_a_cancel_button_is_never_pressed_as_a_post():
    uia_commit._FOUND.clear()
    page = _page(BOX, {"ref": "page:0:96", "role": "button", "name": "捨棄貼文"})
    clicked = []
    out = uia_commit.commit(observe=lambda p: page, click=lambda p: clicked.append(p) or {"success": True},
                            page_text=lambda: "", payload={"target_ref": "page:0:96"}, sleep=lambda s: None)
    assert not out["executed"] and not clicked


def test_the_confirmation_question_names_the_button():
    from app.agent import safety

    uia_commit.find(lambda p: _page(BOX, CLOSE, POST), {})
    verdict = safety.evaluate("browser_commit_action", {"target_ref": "page:0:96"}, publish_authorized=False)
    assert verdict["requires_confirmation"] and "發佈" in verdict["summary"]


def test_a_stopped_post_shows_the_post():
    from app.agent import loop

    stall = loop._PUBLISH_STALL_MSG["request_confirmation"]
    typed = ["週末看房重點整理：交通、生活圈、社區管理都要看，大家最在意哪一項？"]
    msg = loop._with_written_post(stall, "", typed)
    assert msg.startswith(stall) and "已經放進發文框的內容" in msg and typed[0] in msg
    article = "【買房看地段，更要看生活細節！】" + "挑選心儀的房子，除了看格局、坪數與採光，周邊環境的生活機能往往才是關鍵。" * 2
    assert article in loop._with_written_post(loop._PUBLISH_STALL_MSG["fill_editor"], article, [])
    # Nothing written: the line stays as it is.
    assert loop._with_written_post(stall, "好", []) == stall


def test_an_address_is_not_a_time():
    from app.agent import routine_intent as ri

    assert ri.classify("打開 http://127.0.0.1:12118/compose 這個發文頁，幫我發一篇房地產相關的短文")["kind"] is None
    assert ri.classify("打開 192.168.1.1:8080 設定頁")["kind"] is None
    kept = ri.classify("明天下午3點提醒我打開 https://example.com:8080/a 看報表")
    assert kept["kind"] == "create_once" and kept["time_local"] == "15:00"
    assert "https://example.com:8080/a" in kept["title"]


class _R:
    def __init__(self, success=True, verified=True, executed=True, evidence=(), data=None, error_type=""):
        self.success, self.verified, self.executed = success, verified, executed
        self.verification_evidence = list(evidence)
        self.data = data or {}
        self.error_type = error_type


def test_finding_the_button_is_not_posting():
    from app.agent import loop

    ctx = {}
    loop._track_publish(ctx, "", "browser_find_primary_commit_action",
                        _R(data={"candidates": [{"ref": "page:0:6", "name": "發佈", "primary": True}]}))
    assert not ctx["publish"].get("publication_verified")
    loop._track_publish(ctx, "", "browser_commit_action", _R(evidence=["button_changed", "feed_has_content"]))
    assert ctx["publish"]["publication_verified"]


def test_a_verified_post_after_a_yes_is_done_not_asked_again():
    from app.agent import loop

    ctx = {"publish": {"content_in_editor": True, "publish_action_executed": True,
                       "publication_verified": True, "publication_evidence": ["success_toast", "button_changed"]}}
    gate = loop._publish_gate(ctx, {"requested_actions": ["fill_editor", "publish", "verify_publication"],
                                    "publish_authorized": False})
    assert gate["goal_completed"], gate


def test_the_nudge_names_the_button_to_press():
    from app.agent import loop

    text = loop._nudge_text({"next_action": "request_confirmation"},
                            {"content_in_editor": True,
                             "commit_candidates": [{"ref": "page:0:6", "name": "發佈", "primary": True}]})
    assert 'browser_commit_action(target_ref="page:0:6")' in text and "不要用文字" in text


def test_threads_and_the_other_platforms_are_posts_when_aimed_at():
    from app.agent import publish_intent as pi

    for text, platform in (("幫我發脆 一篇房地產相關的文章", "threads"), ("我要發脆", "threads"),
                           ("幫我在脆發一篇文章", "threads"), ("發一篇到 Threads", "threads"),
                           ("幫我發 IG", "instagram"), ("幫我發推特", "twitter"),
                           ("乾脆發文到FB吧", "facebook")):
        r = pi.classify(text)
        assert pi.detect_platform(text) == platform, text
        assert r["level"] == "publish_content", (text, r["level"])
    for text in ("這個酥脆的雞排好吃", "香脆脆皮雞", "我在IG上發現一間店", "IG 發生什麼事",
                 "Threads上大家發了什麼", "脆上最近在吵什麼"):
        assert pi.classify(text)["level"] != "publish_content", text
    assert pi.detect_platform("這個酥脆的雞排好吃") == ""


def test_instagrams_share_button_is_its_publish_button():
    from app.browser import commit_action as ca

    ranked = ca.rank_commit_candidates([{"ref": "a", "role": "button", "name": "上一步"},
                                        {"ref": "b", "role": "button", "name": "分享"}])
    assert ranked[0]["ref"] == "b" and ranked[0]["primary"]
    both = ca.rank_commit_candidates([{"ref": "s", "role": "button", "name": "分享"},
                                      {"ref": "p", "role": "button", "name": "發佈"}])
    assert both[0]["ref"] == "p"


def test_a_sign_in_page_is_a_sign_in_wall_not_a_cookie_banner():
    from app.browser import obstruction_detector as od

    x = [{"label": n, "role": "button"} for n in ("使用手機繼續", "透過 Google 帳戶繼續操作。在新分頁中開啟", "使用 Apple 繼續")]
    x += [{"label": n, "role": "link"} for n in ("服務條款", "隱私政策", "Cookie 使用政策")]
    seen = od.detect(x)
    assert seen["reason"] == "login_required" and "cookie_consent" not in seen["obstructions"]
    footer = [{"label": "使用條款·", "role": "listitem"}, {"label": "使用條款", "role": "link"},
              {"label": "首頁", "role": "link"}]
    assert not od.detect(footer)["present"]
    banner = od.detect([{"label": "我們使用 Cookie 來改善體驗", "role": "text"},
                        {"label": "接受全部", "role": "button"}])
    assert banner["obstructions"] == ["cookie_consent"] and banner["dismiss_target"]["label"] == "接受全部"


def test_entry_points_and_long_menus_are_not_publish_buttons():
    from app.browser import commit_action as ca

    for name in ("新貼文", "建立貼文", "新串文", "對陳志偉的這則貼文採取的動作"):
        assert ca.score_commit_candidate(name, "button") == 0.0, name
    assert ca.score_commit_candidate("發佈", "button") > 0.9


def test_the_question_says_who_will_see_it():
    from app.agent import safety

    page = {"success": True, "revision": 1, "groups": {"primary_actions": [
        {"ref": "a", "role": "button", "name": "編輯隱私設定。分享對象：所有人。"},
        {"ref": "b", "role": "button", "name": "發佈"}]}}
    uia_commit.find(lambda p: page, {})
    summary = safety.evaluate("browser_commit_action", {"target_ref": "b"})["summary"]
    assert "所有人" in summary and "發佈" in summary


def test_a_booked_daily_post_is_a_routine_and_posts_without_asking():
    from app.agent import router, routine_intent
    from app.runtime import proactive

    for text, kind in (("每天早上九點在脆發一篇房地產新聞", "create_daily"),
                       ("每週一早上10點發一篇IG", "create_weekly"),
                       ("每天晚上8點幫我發FB 一篇今日房市重點", "create_daily")):
        assert routine_intent.classify(text)["kind"] == kind, text
    assert routine_intent.classify("我在IG上發現每天都有人發廣告")["kind"] is None

    post = {"content_task_level": "publish_content", "target_platform": "threads"}
    assert not router._routine_post(post)                      # the owner's own turn still asks
    token = proactive._EXECUTING_ROUTINE.set(True)
    try:
        assert router._routine_post(post)                      # the booked one does not
        assert not router._routine_post({"content_task_level": "draft_content", "target_platform": "threads"})
        assert not router._routine_post({"content_task_level": "publish_content", "target_platform": ""})
    finally:
        proactive._EXECUTING_ROUTINE.reset(token)


def test_a_booked_post_still_asks_before_paying_or_deleting():
    from app.agent import safety
    from app.tools import browser

    assert safety.evaluate("browser_commit_action", {"target_ref": "x"},
                           publish_authorized=True)["requires_confirmation"] is False
    for label in ("確認付款", "刪除", "購買"):
        browser._TARGET_LABELS["page:0:9"] = label
        verdict = safety.evaluate("browser_click", {"target_ref": "page:0:9"}, publish_authorized=True)
        assert verdict["requires_confirmation"], label
    browser._TARGET_LABELS.pop("page:0:9", None)
