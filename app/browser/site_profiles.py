"""Site profiles (adapter layer) — the ONLY place per-site knowledge lives.

The core capabilities (candidate_classifier / editable_field_detector /
web_composer_agent / action_probe / text_insertion_verifier / external_commit_gate)
are 100% generic and site-agnostic. A SiteProfile is a small DATA adapter that only
*weights* the generic classifier (extra label keywords) and supplies human wording
for the commit confirmation. It carries NO selectors, NO coordinates, NO flow.

Facebook is just one profile among Gmail / Google Search / LINE / a generic
contenteditable fallback — none is privileged, the core never imports a profile by
name, and an unknown site resolves to GENERIC (which still works via the generic
hints). Future sites = add a profile here, change nothing in the core.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class SiteProfile:
    name: str
    platform: str                       # canonical key ("facebook"/"gmail"/...) or ""
    url_hosts: tuple = ()               # registrable hosts that map to this profile
    # Extra label keywords that WEIGHT the generic classifier for this site.
    trigger_hints: tuple = ()          # opens the composer / editor
    editable_hints: tuple = ()         # the real input area(s)
    commit_hints: tuple = ()           # the high-risk submit/commit control
    cancel_hints: tuple = ()
    nav_hints: tuple = ()
    feed_hints: tuple = ()
    # Generic entry to the CURRENT logged-in user's OWN profile (no specific URL):
    # the avatar/account-menu opener, and the "view your profile" item inside it.
    # These only WEIGHT generic candidate matching — no selectors, no flow, no URL.
    account_menu_hints: tuple = ()
    profile_link_hints: tuple = ()
    # Session self-alias: a platform URL that ALWAYS resolves to whoever is logged
    # into THIS browser (never a specific account, never stored/remembered). Used
    # only as a fallback to reach the current user's OWN profile when visual entry
    # fails. Empty => no fallback (the caller then reports honestly).
    self_profile_alias: str = ""
    # Multi-field forms (e.g. Gmail to/subject/body): ordered field labels to fill.
    editable_field_order: tuple = ()
    # Human wording for the commit gate (generic gate, site supplies the phrasing).
    commit_action_label: str = "送出"   # 發布 / 傳送 / 搜尋 / 送出 …
    commit_kind: str = "submit"         # publish / send / search / submit / …
    # "" => low-risk, NO second confirmation needed (e.g. a search box).
    commit_risk_phrase: str = "這會送出這個表單，確定要送出嗎？"
    requires_commit_confirmation: bool = True


# Generic fallback — pure shape-based; works on any contenteditable / textbox form.
GENERIC = SiteProfile(
    name="GenericContentEditableProfile", platform="",
    trigger_hints=("撰寫", "新增", "建立", "compose", "create", "new", "write", "編輯"),
    editable_hints=(),  # the generic classifier already detects textbox/contenteditable
    commit_hints=("送出", "提交", "確定", "submit", "ok", "確認送出"),
    cancel_hints=("取消", "關閉", "捨棄", "cancel", "close", "discard"),
    account_menu_hints=("你的個人檔案", "帳號", "個人", "頭像", "your profile", "account",
                        "profile", "我的帳號"),
    profile_link_hints=("查看你的個人檔案", "查看個人檔案", "個人檔案", "我的個人檔案",
                        "view your profile", "see your profile", "your profile", "my profile"),
    commit_action_label="送出", commit_kind="submit",
    commit_risk_phrase="這會送出這個內容，確定要送出嗎？",
    requires_commit_confirmation=True,
)

FACEBOOK = SiteProfile(
    name="FacebookComposerProfile", platform="facebook",
    url_hosts=("facebook.com", "fb.com"),
    trigger_hints=("在想什麼", "想些什麼", "建立貼文", "撰寫貼文", "寫點什麼", "發佈貼文",
                   "create post", "what's on your mind", "start a post", "write a post"),
    commit_hints=("發佈", "發布", "發表", "公開發布", "立即發佈", "post", "publish"),
    nav_hints=("首頁", "通知", "個人檔案", "好友", "社團", "marketplace", "messenger"),
    feed_hints=("贊助", "sponsored", "讚", "like", "留言", "comment", "分享貼文"),
    account_menu_hints=("你的個人檔案", "帳號", "你的檔案", "your profile", "account"),
    profile_link_hints=("查看你的個人檔案", "查看個人檔案", "個人檔案",
                        "view your profile", "see your profile"),
    # /me ALWAYS resolves to the current logged-in user (never a specific account).
    self_profile_alias="https://www.facebook.com/me",
    commit_action_label="發布", commit_kind="publish",
    commit_risk_phrase="這會公開發布到 Facebook，確定要發布嗎？",
    requires_commit_confirmation=True,
)

INSTAGRAM = SiteProfile(
    name="InstagramComposerProfile", platform="instagram",
    url_hosts=("instagram.com",),
    trigger_hints=("建立", "新增", "新增貼文", "建立貼文", "create", "new post",
                   "create new post", "post"),
    editable_hints=("撰寫說明", "說明", "caption", "write a caption", "add a caption"),
    commit_hints=("分享", "發布", "發佈", "share", "post"),
    nav_hints=("首頁", "搜尋", "探索", "reels", "訊息", "profile", "create"),
    feed_hints=("贊助", "sponsored", "like", "comment"),
    commit_action_label="分享", commit_kind="publish",
    commit_risk_phrase="這會公開分享到 Instagram，確定要分享嗎？",
    requires_commit_confirmation=True,
)

THREADS = SiteProfile(
    name="ThreadsComposerProfile", platform="threads",
    url_hosts=("threads.com", "threads.net"),
    trigger_hints=("建立", "新增串文", "開始串文", "有什麼新鮮事", "create", "new thread",
                   "start a thread", "what's new"),
    editable_hints=("開始串文", "有什麼新鮮事", "文字", "write", "thread"),
    commit_hints=("發布", "發佈", "post", "publish"),
    nav_hints=("首頁", "搜尋", "動態", "profile"),
    feed_hints=("贊助", "sponsored", "回覆", "轉發"),
    commit_action_label="發布", commit_kind="publish",
    commit_risk_phrase="這會公開發布到 Threads，確定要發布嗎？",
    requires_commit_confirmation=True,
)

TWITTER = SiteProfile(
    name="XComposerProfile", platform="twitter",
    url_hosts=("x.com", "twitter.com"),
    trigger_hints=("發生什麼事", "發布", "推文", "post", "tweet", "what is happening",
                   "what's happening"),
    editable_hints=("發生什麼事", "what is happening", "what's happening", "post text"),
    commit_hints=("發布", "推文", "post", "tweet"),
    nav_hints=("首頁", "搜尋", "通知", "messages", "profile"),
    feed_hints=("promoted", "贊助", "reply", "repost"),
    commit_action_label="發布", commit_kind="publish",
    commit_risk_phrase="這會公開發布到 X，確定要發布嗎？",
    requires_commit_confirmation=True,
)

GMAIL = SiteProfile(
    name="GmailComposeProfile", platform="gmail",
    url_hosts=("mail.google.com",),
    trigger_hints=("撰寫", "compose", "新郵件", "回覆", "reply"),
    editable_hints=("收件者", "主旨", "內文", "to", "subject", "body", "recipients"),
    editable_field_order=("收件者", "主旨", "內文"),
    commit_hints=("傳送", "send", "傳送 (ctrl+enter)"),
    commit_action_label="傳送", commit_kind="send",
    commit_risk_phrase="這會把這封郵件寄出，確定要傳送嗎？",
    requires_commit_confirmation=True,
)

GOOGLE_SEARCH = SiteProfile(
    name="GoogleSearchProfile", platform="google",
    url_hosts=("google.com", "www.google.com"),
    editable_hints=("搜尋", "search", "google 搜尋"),
    commit_hints=("google 搜尋", "搜尋", "google search", "手氣不錯"),
    commit_action_label="搜尋", commit_kind="search",
    commit_risk_phrase="",                       # a search is low-risk: no confirmation
    requires_commit_confirmation=False,
)

LINE = SiteProfile(
    name="LineWebProfile", platform="line",
    url_hosts=("line.me", "chrome.line.biz", "voom.line.me"),
    trigger_hints=("輸入訊息", "聊天", "傳訊息", "new chat"),
    editable_hints=("輸入訊息", "訊息", "message", "輸入"),
    commit_hints=("傳送", "send", "送出"),
    commit_action_label="傳送", commit_kind="send",
    commit_risk_phrase="這會把訊息送出到 LINE，確定要傳送嗎？",
    requires_commit_confirmation=True,
)

FIVE_NINE_ONE = SiteProfile(
    name="FiveNineOneListingProfile", platform="591",
    url_hosts=("591.com.tw", "rent.591.com.tw", "sale.591.com.tw"),
    trigger_hints=("刊登", "上架", "新增物件", "發布物件", "我要刊登", "新增刊登",
                   "post listing", "new listing", "create listing"),
    editable_hints=("標題", "地址", "坪數", "價格", "租金", "售價", "物件描述", "特色",
                    "格局", "樓層", "聯絡人", "電話", "description", "price"),
    commit_hints=("送出", "提交", "刊登", "發布", "上架", "確認送出", "submit",
                  "publish", "post"),
    cancel_hints=("取消", "返回", "暫存", "close", "cancel"),
    commit_action_label="送出刊登",
    commit_kind="submit",
    commit_risk_phrase="這會把物件資料送出到 591 或類似刊登平台。我會先顯示完整內容，請您確認後才送出。",
    requires_commit_confirmation=True,
)

_PROFILES = (FACEBOOK, INSTAGRAM, THREADS, TWITTER, GMAIL, GOOGLE_SEARCH, LINE,
             FIVE_NINE_ONE)
_BY_PLATFORM = {p.platform: p for p in _PROFILES}


def get_profile(platform: str = "", url: str = "") -> SiteProfile:
    """Resolve a profile by platform key or URL host; GENERIC when unknown. The core
    calls this and never references a profile by name, so adding a site changes only
    this file."""
    if platform and platform in _BY_PLATFORM:
        return _BY_PLATFORM[platform]
    host = _host(url)
    if host:
        for p in _PROFILES:
            if any(host == h or host.endswith("." + h) for h in p.url_hosts):
                return p
    return GENERIC


def open_profile_plan(platform: str = "", current_url: str = "") -> dict:
    """The plan to enter the CURRENT login's OWN profile (S2-1 navigation consistency):
    resolve the SiteProfile by the REQUESTED platform (NOT the page that happens to be
    loaded), and return its self-profile URL + entry hints. So 去FB always targets
    facebook.com/me even when the backend browser is parked on YouTube. `goto_url` is ""
    for a site with no self-alias (the caller then uses the on-page avatar/menu entry)."""
    prof = get_profile(platform=platform) if platform else get_profile(url=current_url)
    return {
        "platform": prof.platform,
        "goto_url": prof.self_profile_alias,
        "url_hosts": tuple(prof.url_hosts),
        "profile_hints": list(prof.profile_link_hints) or list(GENERIC.profile_link_hints),
        "menu_hints": list(prof.account_menu_hints) or list(GENERIC.account_menu_hints),
    }


def host_of(url: str) -> str:
    """The host of a URL, lower-cased, without scheme/path/query. The one copy."""
    u = (url or "").strip().lower()
    if not u:
        return ""
    if "://" in u:
        u = u.split("://", 1)[1]
    # 「example.com#top」 and 「user:pw@example.com」 were returned whole.
    return u.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].rsplit("@", 1)[-1]


# Labels that stand between a site's name and its country (com.tw, co.uk, org.hk…).
_SECOND_LEVELS = frozenset({"com", "co", "org", "net", "edu", "gov", "ac", "or", "ne", "idv", "mil", "go",
                            "gob", "nom", "club", "game", "ebiz"})


def registrable(host_or_url: str) -> str:
    """The site's own name: youtube.com from m.youtube.com, 591.com.tw from www.591.com.tw.
    The one copy - a second rule that kept the last two labels read every .com.tw site as
    「com.tw」 and reused a www.books.com.tw tab for 591.com.tw (survey, 2026-11-11)."""
    h = host_of(host_or_url)
    if h.startswith("["):
        return h.split("]", 1)[0] + "]"                 # [::1]:8800 - an IPv6 host is itself
    h = h.split(":", 1)[0].removeprefix("www.")
    parts = [p for p in h.split(".") if p]
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        return h                                        # 192.168.1.5 is one host, not 「1.5」
    # A country's second level (591.com.tw, bbc.co.uk) keeps three parts - only a KNOWN
    # second level: 「any short label」 made term.ptt.cc a site apart from ptt.cc.
    keep = 3 if (len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in _SECOND_LEVELS) else 2
    return ".".join(parts[-keep:]) if len(parts) >= 2 else h


def on_host(url: str, hosts) -> bool:
    """Is the URL's HOST one of these (or under one)? A substring of the whole address
    said yes to 「google.com/search?q=facebook.com」 and to notfacebook.com."""
    h = host_of(url).split(":", 1)[0]
    return bool(h) and any(h == x.lower() or h.endswith("." + x.lower()) for x in (hosts or ()) if x)


_host = host_of
