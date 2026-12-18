"""What the first real look-only observation of Facebook (2026-11-17) showed.

The real zh-TW composer entry writes the name FIRST - 「測試帳號，在想些什麼？」 - so the
recognizer found the entry but read the identity as unknown; and the record kept that
entry with the full name, while names are only ever stored masked. Names here are
fictional."""
from __future__ import annotations

from app.social import recognize


def _page(*names):
    return {"url": "https://www.facebook.com/", "text": "首頁 動態消息",
            "elements": [{"role": "button", "name": n, "bounds": [0, 0, 10, 10]} for n in names],
            "ocr_lines": [], "source": "uia+ocr"}


EXPECTED = {"platform": "facebook", "kind": "profile", "identity": "林好事", "identity_aliases": []}


def test_the_name_first_composer_entry_names_the_account():
    rec = recognize.recognize(_page("林好事，在想些什麼？", "相片／影片", "首頁", "Marketplace"), EXPECTED)
    assert rec["identity"]["seen"] == ["林好事"]
    assert rec["identity"]["matches_expected"] is True
    assert "identity_unknown" not in rec["hold_reasons"]


def test_the_name_first_entry_of_another_account_is_wrong_account():
    rec = recognize.recognize(_page("王別人，在想些什麼？", "相片／影片", "首頁"), EXPECTED)
    assert rec["decision"] == recognize.HOLD
    assert {"wrong_account", "identity_conflict"} & set(rec["hold_reasons"])


def test_an_ordinary_sentence_with_a_comma_is_not_a_name():
    rec = recognize.recognize(_page("今天天氣很好，在想些什麼要吃"), EXPECTED)
    assert rec["identity"]["seen"] == []


def test_a_threads_page_that_names_instagram_is_still_threads():
    """First real Threads observation (2026-11-18): navigation words every platform uses and
    a mention of Instagram read the page as Instagram, and it held as platform_mismatch."""
    obs = {"url": "https://www.threads.com/", "title": "首頁 • Threads",
           "text": "首頁 搜尋 通知 個人檔案 Instagram",
           "elements": [{"role": "link", "name": n} for n in ("首頁", "搜尋", "通知", "個人檔案", "建立 新串文")],
           "ocr_lines": [], "source": "uia+ocr"}
    rec = recognize.recognize(obs, {"platform": "threads", "kind": "account", "identity": "林好事"})
    assert rec["platform"] == "threads"
    assert "platform_mismatch" not in rec["hold_reasons"]
    assert rec["platform_evidence"]["by_cues"] in ("threads", "")


def test_a_past_post_kept_without_a_time_zone_does_not_break_planning():
    """The preview log (2026-11-17/18) showed 「assignment 7 tick failed: can't subtract
    offset-naive and offset-aware datetimes」 every minute: a demo script kept a past post
    with `datetime.now().isoformat()`, and planning a zoned slot against it raised."""
    from app.social import editorial_memory

    editorial_memory.note_published(7, {"slot": "2026-11-14T09:00:26.143349", "text": "示範",
                                        "plan": {"topic": "冰箱溫度", "angle": "實用小技巧"}})
    near = editorial_memory.recent_subjects(7, days=14, slot="2026-11-19T09:00:00+08:00")
    far = editorial_memory.recent_subjects(7, days=2, slot="2026-11-19T09:00:00+08:00")
    assert [e["topic"] for e in near] == ["冰箱溫度"] and far == []


def test_making_an_account_is_not_a_composer_entry():
    """First real Instagram observation (2026-11-18): the sign-in page's 「建立新帳號」
    matched Instagram's entry word 「建立」 and was listed as a composer entry."""
    obs = {"url": "https://www.instagram.com/", "title": "Instagram", "text": "登入 Instagram",
           "elements": [{"role": "link", "name": "建立新帳號"}, {"role": "button", "name": "登入"},
                        {"role": "edit", "name": "手機號碼、用戶名稱或電子郵件地址"}, {"role": "edit", "name": "密碼"}],
           "ocr_lines": [], "source": "uia+ocr"}
    rec = recognize.recognize(obs, {"platform": "instagram", "kind": "account", "identity": "林好事"})
    assert rec["composer_entries"] == []
    assert rec["decision"] == recognize.HOLD and rec["page_kind"] == "sign_in_wall"
    feed = recognize.recognize({**obs, "elements": [{"role": "link", "name": "建立"}, {"role": "link", "name": "首頁"}],
                                "text": "Instagram"}, {"platform": "instagram", "identity": "林好事"})
    assert feed["composer_entries"] == ["建立"]


def test_viewing_a_picture_is_not_a_media_entry():
    """Someone else's public page (2026-11-18): links that look at photos and a photo's own
    description were listed as places to add media."""
    obs = {"url": "https://www.facebook.com/somepage", "text": "首頁 動態消息",
           "elements": [{"role": "link", "name": "查看所有相片"}, {"role": "link", "name": "查看個人檔案封面相片"},
                        {"role": "link", "name": "未提供相片說明。"}, {"role": "tab", "name": "相片"},
                        {"role": "button", "name": "相片／影片"}, {"role": "link", "name": "首頁"}],
           "ocr_lines": [], "source": "uia+ocr"}
    rec = recognize.recognize(obs, {"platform": "facebook", "kind": "page", "identity": "林好事"})
    assert rec["media_entries"] == ["相片／影片"]


def test_one_dialog_read_twice_is_listed_once():
    """First real composer opened (2026-11-18): Chrome gives the same web dialog to UIA as
    a dialog and as a window, and 「建立貼文」 was listed twice."""
    obs = {"url": "https://www.facebook.com/", "text": "建立貼文",
           "elements": [{"role": "dialog", "name": "建立貼文"}, {"role": "window", "name": "建立貼文"},
                        {"role": "edit", "name": "林好事，在想些什麼？"}, {"role": "button", "name": "發佈"},
                        {"role": "button", "name": "相片／影片"}],
           "ocr_lines": [], "source": "uia+ocr"}
    rec = recognize.recognize(obs, EXPECTED)
    assert [d["name"] for d in rec["dialogs"]] == ["建立貼文"]


def test_the_threads_nav_avatar_names_the_account_and_is_never_stored_as_written():
    """First real Threads composer look (2026-11-18): Threads labels its own nav avatar
    「Threads 用戶大頭貼照 <handle> <display name> 載入中……」. It was not read as the
    account, and the record kept the display name whole."""
    obs = {"url": "https://www.threads.com/", "title": "首頁 • Threads", "text": "首頁 搜尋",
           "elements": [{"role": "link", "name": "Threads 用戶大頭貼照 lin.goodday 林好事的小店 載入中……"},
                        {"role": "link", "name": "首頁 首頁"}, {"role": "link", "name": "個人檔案 個人檔案"},
                        {"role": "button", "name": "建立 新串文"}],
           "ocr_lines": [], "source": "uia+ocr"}
    rec = recognize.recognize(obs, {"platform": "threads", "kind": "account", "identity": "lin.goodday"})
    assert rec["identity"]["matches_expected"] is True
    stored = str(recognize.redacted(rec, names=["lin.goodday"]))
    assert "林好事的小店" not in stored and "lin.goodday" not in stored
    nav_like = recognize.redacted({**rec, "navigation": [obs["elements"][0]["name"]]}, names=["lin.goodday"])
    assert nav_like["navigation"] == ["（大頭貼）"]


def test_the_threads_avatar_confirms_by_display_name_too():
    obs = {"url": "https://www.threads.com/", "title": "首頁 • Threads", "text": "首頁",
           "elements": [{"role": "link", "name": "Threads 用戶大頭貼照 lin.goodday 林好事的小店 載入中……"},
                        {"role": "button", "name": "建立 新串文"}],
           "ocr_lines": [], "source": "uia+ocr"}
    rec = recognize.recognize(obs, {"platform": "threads", "kind": "account", "identity": "林好事的小店"})
    assert rec["identity"]["matches_expected"] is True
    assert "林好事的小店" not in str(recognize.redacted(rec, names=["林好事的小店"]))


def test_a_policy_link_is_not_a_place_to_add_media():
    """Threads with the new test account (2026-11-18): the feed's link 「《Threads 附加隱私政策》」
    matched the media word 附加 and was listed as a place to attach pictures."""
    obs = {"url": "https://www.threads.com/", "title": "首頁 • Threads", "text": "首頁",
           "elements": [{"role": "link", "name": "《Threads 附加隱私政策》"},
                        {"role": "button", "name": "附加媒體"}, {"role": "button", "name": "建立 新串文"}],
           "ocr_lines": [], "source": "uia+ocr"}
    rec = recognize.recognize(obs, {"platform": "threads", "kind": "account", "identity": "林好事"})
    assert rec["media_entries"] == ["附加媒體"]


def test_continue_with_instagram_is_a_sign_in_wall_not_a_signed_in_account():
    """Threads with the new test account (2026-11-18): signed out, Threads showed an unnamed
    window 「使用 Instagram 繼續」 with the Instagram account's avatar. The record said the
    account matched and called the window unknown; the owner looked and saw the offer."""
    obs = {"url": "https://www.threads.com/", "title": "Threads", "text": "首頁",
           "elements": [{"role": "window", "name": "", "bounds": [0, 0, 521, 335]},
                        {"role": "link", "name": "Threads 用戶大頭貼照 lin.goodday 林好事的小店 載入中……"},
                        {"role": "button", "name": "使用 Instagram 繼續"},
                        {"role": "link", "name": "首頁 首頁"}, {"role": "button", "name": "建立 新串文"}],
           "ocr_lines": [], "source": "uia+ocr"}
    rec = recognize.recognize(obs, {"platform": "threads", "kind": "account", "identity": "lin.goodday"})
    assert rec["page_kind"] == "sign_in_wall" and rec["decision"] == recognize.HOLD
    assert rec["identity"]["matches_expected"] is False
    assert "unexpected_dialog" not in rec["hold_reasons"]
    signed_in = recognize.recognize({**obs, "elements": obs["elements"][1:2] + obs["elements"][3:]},
                                    {"platform": "threads", "kind": "account", "identity": "lin.goodday"})
    assert signed_in["page_kind"] == "feed_or_profile" and signed_in["identity"]["matches_expected"] is True


def test_an_english_word_inside_an_account_name_is_not_navigation():
    """Threads signed in (2026-11-18): a link named after an account ending in 「home」 was
    listed as navigation, and so stored as written."""
    obs = {"url": "https://www.threads.com/", "title": "首頁 • Threads", "text": "首頁",
           "elements": [{"role": "link", "name": "goodhome"}, {"role": "link", "name": "Home"},
                        {"role": "link", "name": "首頁 首頁"}, {"role": "button", "name": "新串文"}],
           "ocr_lines": [], "source": "uia+ocr"}
    rec = recognize.recognize(obs, {"platform": "threads", "kind": "account", "identity": "林好事"})
    assert "goodhome" not in rec["navigation"] and "Home" in rec["navigation"]


def test_the_unnamed_threads_composer_is_known_by_what_is_in_it():
    """Threads composer opened (2026-11-18): the composer is an unnamed 「window」 (621x277)
    holding 「發佈」, 「附加影音內容」 and 「附加文字」; it held as an unknown dialog."""
    win = {"role": "window", "name": "", "bounds": [400, 200, 1021, 477]}
    obs = {"url": "https://www.threads.com/", "title": "首頁 • Threads", "text": "首頁",
           "elements": [win,
                        {"role": "button", "name": "附加影音內容", "bounds": [420, 400, 450, 430]},
                        {"role": "button", "name": "附加文字", "bounds": [460, 400, 490, 430]},
                        {"role": "button", "name": "發佈", "bounds": [950, 430, 1010, 465]},
                        {"role": "group", "name": "", "bounds": [420, 260, 1000, 300]},
                        {"role": "edit", "name": "", "bounds": [430, 300, 990, 340]},
                        {"role": "edit", "name": "搜尋", "bounds": [0, 50, 200, 80]},
                        {"role": "link", "name": "首頁 首頁", "bounds": [0, 0, 40, 40]},
                        {"role": "button", "name": "新串文", "bounds": [100, 100, 300, 140]}],
           "ocr_lines": [], "source": "uia+ocr"}
    rec = recognize.recognize(obs, {"platform": "threads", "kind": "account", "identity": "林好事"})
    assert [d["kind"] for d in rec["dialogs"]] == ["composer"]
    assert "unexpected_dialog" not in rec["hold_reasons"]
    assert rec["composer_stage"] == "compose" and rec["page_kind"] == "composer"
    assert rec["media_entries"] == ["附加影音內容"]
    assert rec["composer_box"] == ["（發文框）"]
    stored = recognize.redacted(rec)["dialogs"][0]
    assert stored["inside_roles"] == ["button", "edit", "group"] and stored["name"] == ""
    # an unnamed window holding nothing of a composer is still unknown
    other = recognize.recognize({**obs, "elements": [win, {"role": "button", "name": "關閉",
                                                            "bounds": [990, 210, 1010, 230]}]},
                                {"platform": "threads", "kind": "account", "identity": "林好事"})
    assert "unexpected_dialog" in other["hold_reasons"]


def test_instagrams_create_menu_of_plain_links_is_a_menu():
    """Instagram composer level (2026-11-18): 「建立」 opens 貼文／直播視訊／廣告 as links, not
    menu items; the look saw nothing and the owner had to look for us. A single 「貼文」
    (a profile's own tab or link) is not a menu."""
    base = [{"role": "link", "name": "首頁"}, {"role": "link", "name": "新貼文 建立"}]
    obs = {"url": "https://www.instagram.com/", "title": "Instagram", "text": "首頁",
           "elements": base + [{"role": "link", "name": "貼文"}, {"role": "link", "name": "直播視訊"},
                               {"role": "link", "name": "廣告"}],
           "ocr_lines": [], "source": "uia+ocr"}
    rec = recognize.recognize(obs, {"platform": "instagram", "kind": "account", "identity": "林好事"})
    assert rec["menu_items"] == ["貼文", "直播視訊", "廣告"] and rec["composer_stage"] == "choose_kind"
    doubled = recognize.recognize({**obs, "elements": base + [{"role": "image", "name": "新貼文"},
                                                              {"role": "link", "name": "貼文 貼文"},
                                                              {"role": "image", "name": "貼文"},
                                                              {"role": "link", "name": "廣告 廣告"}]},
                                  {"platform": "instagram", "kind": "account", "identity": "林好事"})
    assert doubled["menu_items"] == ["貼文", "廣告"]
    assert "link:貼文 貼文" in doubled["menu_candidates"]
    alone = recognize.recognize({**obs, "elements": base + [{"role": "tab", "name": "貼文"},
                                                            {"role": "link", "name": "貼文"}]},
                                {"platform": "instagram", "kind": "account", "identity": "林好事"})
    assert alone["menu_items"] == [] and alone["composer_stage"] == ""


def test_the_owner_given_name_is_masked_even_when_not_read_as_a_name():
    rec = recognize.recognize(_page("林好事 在想些什麼", "首頁"), EXPECTED)
    out = recognize.redacted(rec, names=["林好事"])
    stored = str(out)
    assert "林好事" not in stored and "林＊＊" in stored


# ---- the second real Page look (2026-12-09) ---------------------------------------------------

def test_a_name_the_screen_spaces_differently_is_masked_too():
    from app.social import recognize

    rec = {"identity": {"seen": []}, "navigation": ["好宅 AI 日常，Messenger", "好宅AI日常", "好宅  ai  日常 的封面", "首頁"],
           "menu_candidates": ["heading:好宅 AI 日常"]}
    kept = recognize.redacted(rec, names=["好宅AI日常"])
    text = " ".join(kept["navigation"] + kept["menu_candidates"])
    assert "日常" not in text and "AI" not in text.upper().replace("（", "") and "首頁" in kept["navigation"]
    assert kept["navigation"][0].endswith("，Messenger")


def test_the_photos_tab_of_a_page_is_not_a_place_to_add_media():
    from app.social import recognize
    from tests.social_fixtures import FB, FB_NAV, b, obs

    look = obs(FB + "profile.php?id=61500000000001",
               FB_NAV + [b("貼文", "tabitem"), b("相片", "tabitem"), b("相片", "link"), b("相片／影片", "button")], "x")
    rec = recognize.recognize(look, {"platform": "facebook", "kind": "page", "identity": "好宅日常"})
    assert rec["media_entries"] == ["相片／影片"]
