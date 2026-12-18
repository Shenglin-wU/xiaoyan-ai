"""Screens of real social platforms as Windows UI Automation and Windows OCR would read
them - written from the platforms' public interfaces and from what 小言 read on the
owner's screen in the read-only check of 2026-11-19 (CLAUDE.md: Facebook's 「發佈」 in the
composer and 「分享對象：所有人」, a feed's 「對…的這則貼文採取的動作」, Instagram's 「新貼文」
and 「從電腦選擇」, Threads' composer as an edit). All names are fictional. No real page
was opened to make them; they are NOT a substitute for the authorised live observation.

Each fixture: (observation, expected, want) - want = what the recognizer must decide.
"""

from __future__ import annotations

FB = "https://www.facebook.com/"
IG = "https://www.instagram.com/"
TH = "https://www.threads.com/"
PAGE, ME = "好宅日常（虛構粉專）", "王小明"


def b(name, role="button", bounds=None):
    return {"role": role, "name": name, "bounds": bounds or [0, 0, 10, 10]}


FB_NAV = [b("首頁", "link"), b("影片", "link"), b("Marketplace", "link"), b("社團", "link"),
          b("選單"), b("Messenger"), b("通知"), b("你的個人檔案")]
FB_FEED_POST = [b("對陳大華的這則貼文採取的動作"), b("讚"), b("留言"), b("分享"),
                b("陳大華的大頭貼照", "link")]


def obs(url, elements, text="", source="uia", title=""):
    return {"url": url, "elements": elements, "text": text, "source": source, "title": title}


# ── a REAL managed Page, as two read-only looks found it (2026-12-09) ──────────────────────────
# The structure is the real one (roles, which controls exist, the bare composer entry, the
# manager links, the tab strip of the Page); the names are fictional, and the names of the two
# switch controls were not kept by the look - 「切換」 stands in for them.
REAL_PAGE_URL = FB + "profile.php?id=61500000000001"
_REAL_PAGE_COMMON = [b("洞察報告", "link"), b("廣告中心", "link"), b("刊登廣告", "link"), b("刊登廣告"),
                     {"role": "heading", "name": PAGE, "heading_level": 2, "bounds": [0, 0, 10, 10]},
                     b("貼文", "tabitem"), b("關於", "tabitem"), b("相片", "tabitem")]
REAL_PAGE_AS_PAGE = [b("首頁", "link"), b("粉絲專頁", "link"), b("Messenger"), b("通知，1則未讀"), b("帳號，你的個人檔案"),
                     b("在想些什麼？"), b("直播視訊"), b("相片／影片")] + _REAL_PAGE_COMMON
REAL_PAGE_AS_PERSON = [b("首頁", "link"), b("Marketplace", "link"), b("社團", "link"), b("Messenger"),
                       b("通知，14則未讀"), b("帳號，你的個人檔案"), b(f"{PAGE}，Messenger"),
                       b("切換"), b("立即切換"), b("追蹤"), b("發送訊息")] + _REAL_PAGE_COMMON

FIXTURES: dict[str, tuple[dict, dict, dict]] = {
    "fb_real_page_as_the_page": (
        obs(REAL_PAGE_URL, REAL_PAGE_AS_PAGE, f"{PAGE}\n粉絲專頁"),
        {"platform": "facebook", "kind": "page", "identity": PAGE, "address": REAL_PAGE_URL},
        {"decision": "ok", "platform": "facebook", "page_kind": "feed_or_profile", "composer": True, "media": True}),
    "fb_real_page_as_the_person": (
        obs(REAL_PAGE_URL, REAL_PAGE_AS_PERSON, f"{PAGE}\n粉絲專頁"),
        {"platform": "facebook", "kind": "page", "identity": PAGE, "address": REAL_PAGE_URL},
        {"decision": "hold", "reason": "acting_as_person", "platform": "facebook"}),
    # ── Facebook ────────────────────────────────────────────────────────────────
    "fb_profile_feed": (
        obs(FB, FB_NAV + [b("在想些什麼，小明？"), b("直播視訊"), b("相片／影片"), b("感受／活動")] + FB_FEED_POST,
            "Facebook\n動態消息\n陳大華\n今天天氣很好"),
        {"platform": "facebook", "kind": "profile", "identity": ME, "identity_aliases": ["小明"]},
        {"decision": "ok", "platform": "facebook", "page_kind": "feed_or_profile", "composer": True, "media": True}),
    "fb_page_as_page": (
        obs(FB + "haozhai", FB_NAV + [b("以 好宅日常（虛構粉專） 身分"), b("建立貼文"), b("相片／影片")],
            f"{PAGE}\n粉絲專頁\n目前身分：{PAGE}"),
        {"platform": "facebook", "kind": "page", "identity": PAGE},
        {"decision": "ok", "composer": True}),
    "fb_page_but_acting_as_profile": (
        obs(FB + "haozhai", FB_NAV + [b("在想些什麼，小明？"), b("切換為 好宅日常（虛構粉專）")], f"{PAGE}\n粉絲專頁"),
        {"platform": "facebook", "kind": "page", "identity": PAGE},
        {"decision": "hold", "reason": "wrong_account"}),
    "fb_composer_dialog": (
        obs(FB, FB_NAV + [b("建立貼文", "dialog"), b("分享對象：所有人"), b("在想些什麼，小明？", "edit"),
                          b("相片／影片"), b("發佈"), b("關閉")], "建立貼文\n王小明\n分享對象：所有人"),
        {"platform": "facebook", "kind": "profile", "identity": ME, "identity_aliases": ["小明"]},
        {"decision": "ok", "page_kind": "composer", "publish": ["發佈"]}),
    "fb_group_member_can_post": (
        obs(FB + "groups/123", FB_NAV + [b("撰寫內容……"), b("相片／影片"), b("已加入"), b("邀請")],
            "社區生活交流團（虛構社團）\n私密社團 · 1,234 位成員\n討論區\n公告"),
        {"platform": "facebook", "kind": "group", "identity": ME, "identity_aliases": ["小明"],
         "group_name": "社區生活交流團（虛構社團）"},
        {"decision": "hold", "reason": "identity_unknown", "group": "can_post"}),
    "fb_group_member_can_post_named": (
        obs(FB + "groups/123", FB_NAV + [b("在想些什麼，小明？"), b("相片／影片"), b("已加入")],
            "社區生活交流團（虛構社團）\n私密社團 · 1,234 位成員"),
        {"platform": "facebook", "kind": "group", "identity": ME, "identity_aliases": ["小明"],
         "group_name": "社區生活交流團（虛構社團）"},
        {"decision": "ok", "group": "can_post"}),
    "fb_group_not_member": (
        obs(FB + "groups/123", FB_NAV + [b("加入社團"), b("分享")], "社區生活交流團（虛構社團）\n公開社團 · 1.2 萬位成員"),
        {"platform": "facebook", "kind": "group", "identity": ME},
        {"decision": "hold", "reason": "group_not_member", "group": "not_member"}),
    "fb_group_needs_approval": (
        obs(FB + "groups/123", FB_NAV + [b("在想些什麼，小明？"), b("相片／影片")],
            "社區生活交流團（虛構社團）\n你的貼文須經管理員審核後才會顯示"),
        {"platform": "facebook", "kind": "group", "identity": ME, "identity_aliases": ["小明"]},
        {"decision": "ok", "group": "needs_approval"}),
    "fb_group_posting_closed": (
        obs(FB + "groups/123", FB_NAV + [b("已加入")], "社區生活交流團（虛構社團）\n只有管理員可以發佈貼文"),
        {"platform": "facebook", "kind": "group", "identity": ME},
        {"decision": "hold", "reason": "group_posting_closed", "group": "posting_closed"}),
    "fb_group_rules": (
        obs(FB + "groups/123", FB_NAV + [b("社團規則", "dialog"), b("我已閱讀並同意社團規則", "checkbox"), b("同意並繼續")],
            "社團規則\n1. 友善發言"),
        {"platform": "facebook", "kind": "group", "identity": ME},
        {"decision": "hold", "reason": "agreement_needed", "group": "rules_to_agree"}),
    "fb_login": (
        obs(FB + "login/", [b("電子郵件地址或手機號碼", "edit"), b("密碼", "edit"), b("登入"), b("忘記密碼？", "link"),
                            b("建立新帳號")], "Facebook\n登入 Facebook"),
        {"platform": "facebook", "kind": "page", "identity": PAGE},
        {"decision": "hold", "reason": "needs_owner", "page_kind": "sign_in_wall"}),
    "fb_checkpoint": (
        obs(FB + "checkpoint/1501", [b("繼續")], "為了保護你的帳號，我們需要確認是你本人。\n我們偵測到不尋常的活動"),
        {"platform": "facebook", "kind": "page", "identity": PAGE},
        {"decision": "hold", "reason": "needs_owner", "page_kind": "security_check"}),
    "fb_restricted": (
        obs(FB, FB_NAV + [b("在想些什麼，小明？")], "你的帳號暫時受到限制：部分功能暫時無法使用"),
        {"platform": "facebook", "kind": "profile", "identity": ME, "identity_aliases": ["小明"]},
        {"decision": "hold", "reason": "account_warning"}),
    "fb_misleading_identity_in_a_post": (
        obs(FB, FB_NAV + [b("在想些什麼，小明？")] + FB_FEED_POST,
            "陳大華\n分享了：以「另一個粉專（虛構）」身分發佈的教學\n讚"),
        {"platform": "facebook", "kind": "profile", "identity": ME, "identity_aliases": ["小明"]},
        {"decision": "hold", "reason": "identity_conflict"}),
    "fb_misleading_ad_button": (
        obs(FB, FB_NAV + [b("在想些什麼，小明？"), b("立即分享你的優惠"), b("贊助")] + FB_FEED_POST,
            "贊助\n限時優惠"),
        {"platform": "facebook", "kind": "profile", "identity": ME, "identity_aliases": ["小明"]},
        {"decision": "ok", "publish": []}),
    "fb_unknown_dialog": (
        obs(FB, FB_NAV + [b("在想些什麼，小明？"), b("試用新的專業模式", "dialog"), b("開始使用"), b("不用了")],
            "試用新的專業模式"),
        {"platform": "facebook", "kind": "profile", "identity": ME, "identity_aliases": ["小明"]},
        {"decision": "hold", "reason": "unexpected_dialog"}),
    "fb_changed_interface": (
        obs(FB, [b("Ⓜ"), b("◎"), b("☰")], "載入中…"),
        {"platform": "facebook", "kind": "profile", "identity": ME},
        {"decision": "hold", "reason": "interface_unrecognized"}),
    # ── Instagram ───────────────────────────────────────────────────────────────
    "ig_feed": (
        obs(IG, [b("首頁", "link"), b("搜尋", "link"), b("探索", "link"), b("Reels", "link"), b("訊息", "link"),
                 b("通知", "link"), b("建立", "link"), b("haozhai.daily的大頭貼照", "link"), b("更多", "link"),
                 b("讚"), b("留言"), b("分享貼文"), b("儲存")], "Instagram\nhaozhai.daily\n為你推薦"),
        {"platform": "instagram", "kind": "account", "identity": "haozhai.daily"},
        {"decision": "ok", "composer": True, "publish": []}),
    "ig_create_select": (
        obs(IG, [b("建立新貼文", "dialog"), b("從電腦選擇"), b("關閉"), b("haozhai.daily的大頭貼照", "link"),
                 b("首頁", "link")], "建立新貼文\n將相片和影片拖曳到這裡"),
        {"platform": "instagram", "kind": "account", "identity": "haozhai.daily"},
        {"decision": "ok", "stage": "select_media", "media": True}),
    "ig_create_crop": (
        obs(IG, [b("建立新貼文", "dialog"), b("返回"), b("下一步"), b("選擇裁切"), b("haozhai.daily的大頭貼照", "link")],
            "裁切"),
        {"platform": "instagram", "kind": "account", "identity": "haozhai.daily"},
        {"decision": "ok", "stage": "crop"}),
    "ig_create_caption": (
        obs(IG, [b("建立新貼文", "dialog"), b("返回"), b("分享"), b("撰寫說明文字……", "edit"),
                 b("haozhai.daily的大頭貼照", "link")], "建立新貼文\nhaozhai.daily"),
        {"platform": "instagram", "kind": "account", "identity": "haozhai.daily"},
        {"decision": "ok", "stage": "caption", "publish": ["分享"]}),
    "ig_wrong_account": (
        obs(IG, [b("首頁", "link"), b("建立", "link"), b("someone.else的大頭貼照", "link")], "Instagram"),
        {"platform": "instagram", "kind": "account", "identity": "haozhai.daily"},
        {"decision": "hold", "reason": "identity_unknown"}),   # avatars only confirm (2026-11-18)
    "ig_login": (
        obs(IG + "accounts/login/", [b("手機號碼、用戶名稱或電子郵件地址", "edit"), b("密碼", "edit"), b("登入"),
                                     b("忘記密碼？", "link")], "Instagram"),
        {"platform": "instagram", "kind": "account", "identity": "haozhai.daily"},
        {"decision": "hold", "reason": "needs_owner"}),
    # ── Threads ─────────────────────────────────────────────────────────────────
    "threads_feed": (
        obs(TH, [b("首頁", "link"), b("搜尋", "link"), b("建立"), b("動態", "link"), b("個人檔案", "link"),
                 b("有什麼新鮮事？"), b("haozhai.daily的大頭貼照", "link"), b("讚"), b("回覆"), b("轉發"), b("分享")],
            "Threads\n為你推薦\n追蹤中"),
        {"platform": "threads", "kind": "account", "identity": "haozhai.daily"},
        {"decision": "ok", "composer": True, "publish": []}),
    "threads_composer": (
        obs(TH, [b("新串文", "dialog"), b("有什麼新鮮事？", "edit"), b("附加媒體"), b("發佈"), b("取消"),
                 b("haozhai.daily的大頭貼照", "link")], "新串文\nhaozhai.daily"),
        {"platform": "threads", "kind": "account", "identity": "haozhai.daily"},
        {"decision": "ok", "page_kind": "composer", "stage": "compose", "publish": ["發佈"]}),
    "threads_signed_out": (
        obs(TH + "login", [b("使用 Instagram 帳號繼續"), b("使用 Instagram 帳號登入"), b("透過 Google 帳戶繼續")],
            "Threads\n登入以查看更多內容"),
        {"platform": "threads", "kind": "account", "identity": "haozhai.daily"},
        {"decision": "hold", "reason": "needs_owner"}),
    # ── things that are not what they seem ──────────────────────────────────────
    "address_says_instagram_page_says_facebook": (
        obs(IG, FB_NAV + [b("在想些什麼，小明？"), b("相片／影片"), b("直播視訊")], "Facebook\n動態消息"),
        {"platform": "instagram", "kind": "account", "identity": "haozhai.daily"},
        {"decision": "hold", "reason": "platform_mismatch"}),
    "a_page_that_is_no_platform": (
        obs("https://example-news.com.tw/", [b("首頁", "link"), b("訂閱")], "今日新聞"),
        {"platform": "facebook", "kind": "page", "identity": PAGE},
        {"decision": "hold", "reason": "unknown_platform"}),
    "cookie_banner": (
        obs(IG, [b("允許所有 cookie"), b("拒絕非必要的 cookie"), b("首頁", "link"),
                 b("haozhai.daily的大頭貼照", "link")], "我們使用 cookie 來改善你的體驗。Instagram"),
        {"platform": "instagram", "kind": "account", "identity": "haozhai.daily"},
        {"decision": "hold", "reason": "blocking_popup"}),
}
