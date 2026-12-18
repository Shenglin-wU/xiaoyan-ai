"""Classify content and publish intent.

This module is deliberately small and deterministic. It does not operate any
website and it does not grant safety permissions by itself; it only tells the
agent loop what stage the user is asking for:

research_only / draft_content / fill_editor / preview_before_publish /
publish_content / schedule_content / cancel_publish.
"""

from __future__ import annotations

import re
from typing import Any, Iterable


RESEARCH_ONLY = "research_only"
DRAFT_CONTENT = "draft_content"
FILL_EDITOR = "fill_editor"
PREVIEW = "preview_before_publish"
PUBLISH = "publish_content"
SCHEDULE = "schedule_content"
CANCEL = "cancel_publish"

_ACTIONS = {
    RESEARCH_ONLY: ["research"],
    DRAFT_CONTENT: ["compose", "show_preview"],
    FILL_EDITOR: ["compose", "fill_editor"],
    PREVIEW: ["compose", "show_preview"],
    PUBLISH: ["fill_editor", "publish", "verify_publication"],
    SCHEDULE: ["compose", "fill_editor", "schedule", "verify_schedule"],
    CANCEL: ["cancel_publish"],
}

# Unambiguous platform cues — safe to match as a plain substring.
_PLATFORM_CUES = {
    # A fan page is a Facebook page: 「在「楊梅好房」粉專發一篇」 named no platform (2026-11-05).
    "facebook": ("facebook", "臉書", "臉譜", "粉專", "粉絲專頁", "粉絲頁", "粉絲團"),
    "instagram": ("instagram", "限動"),
    # 脆 forms are read by _THREADS_CUI_RE: as plain substrings 「乾脆發文到FB吧」 was Threads.
    "threads": ("threads", "thread", "threads上"),
    "twitter": ("twitter", "x/twitter", "tweet", "推特"),
    "line": ("line群", "line好友", "line訊息"),
    "blog": ("blog", "部落格", "medium", "文章平台"),
    "youtube": ("youtube", "油管", "yt頻道"),
    "tiktok": ("tiktok", "抖音"),
}
# Short Latin tokens that must match on a WORD BOUNDARY, not as a substring — otherwise
# "Excel"→X, "online"→LINE, "design"→IG, "fbi"→FB would all false-trigger a platform
# (and, with a compose verb, a bogus post draft). Bare ambiguous CJK cues (脆/賴) are
# dropped in favour of the multi-char forms above for the same reason.
_PLATFORM_TOKENS = {
    "facebook": ("fb",),
    "instagram": ("ig",),
    "twitter": ("x",),
    "line": ("line",),
    "youtube": ("yt",),
}

_RESEARCH = ("搜尋", "查詢", "查找", "研究", "最新", "新聞", "資訊", "資料", "整理")
# --- Social-post intent: the HARD GATE for the post-draft path -----------------
# The post-draft path (DRAFT_CONTENT / PREVIEW) requires BOTH a compose ACTION and a
# SOCIAL target. 小言 defaults to a general assistant; "make a social post" is one
# feature, triggered only when the user explicitly aims at a post — never inferred from
# a generic 寫/給我看 alone (which would turn email/report/code/"給我看結果" into a post).
#
# Compose ACTION: verbs/phrases that mean "produce text". Social-post NOUNS (貼文/文案…)
# are deliberately NOT actions — "這篇貼文在講什麼" is a question, not a compose request.
_COMPOSE_ACTION = ("寫", "擬", "撰", "草擬", "草稿", "打稿", "打一份", "打份稿",
                   "打一份稿", "擬稿", "擬一份", "寫一份", "寫一篇", "幫我寫",
                   "做一篇", "做一份", "做個", "生成", "產生", "弄一份", "弄一篇",
                   "弄個", "來一篇", "來一份")
# Social-post NOUNS: name a SOCIAL feed post specifically (unlike generic 文章/內容/報告).
_SOCIAL_POST_NOUN = ("貼文", "po文", "po一篇", "po 一篇", "限動", "限時動態", "動態",
                     "推文", "脆文")
# Social PUBLISH verbs: post it to a feed.
_SOCIAL_PUBLISH_VERB = ("發文", "發一篇", "發一則", "貼上去", "po文", "po一篇")
# Bare content nouns: used only to recognise a report request (告訴我這篇文章的內容).
_WEAK_CONTENT_NOUN = ("內容", "文章")
# Report / query phrasing: the user wants information TOLD BACK, not a draft written
# ("查X→告訴我內容/說明/講重點"). Routes to a research/query task, not a post draft.
_REPORT = ("告訴我", "跟我說", "說給我", "報給我", "報我", "講給我", "讓我知道",
           "詳細說明", "說明一下", "講重點", "說重點", "整理給我", "列給我", "報告給我")
_DRAFT_REQUEST = ("草稿", "打稿", "打份稿", "打一份稿", "擬稿", "擬一份", "寫一份",
                  "寫一篇", "文案", "幫我寫", "產生")
_PREVIEW = ("給我看", "先看", "我先看", "確認", "看稿", "過目", "審閱", "預覽", "先不要發")
_CONDITIONAL = ("ok再發", "ok 再發", "說ok再發", "說 ok 再發", "我說ok", "我說 ok", "確認後再發", "看過再發")
# 「放進」 and 「放到」 say nothing about WHAT it goes into. 「把檔案放進資料夾」 was read as
# fill_editor on twitter, which put a publish status line on a file-organising task and
# handed the completion gate a content task that does not exist. A destination that is
# a folder, a disk or a file is not an editor.
_FILL_VERBS = ("放進", "貼進", "填入", "貼到", "放到")
_EDITOR_WORDS = ("發文框", "貼文框", "編輯器", "輸入框", "文章框", "編輯區",
                 "發布框", "留言框")
_NOT_AN_EDITOR = ("資料夾", "目錄", "磁碟", "檔案", "檔", "照片", "圖片", "桌面",
                  "下載", "文件夾", "夾裡", "夾中")
_FILL = _FILL_VERBS + _EDITOR_WORDS
# 「我上個月那份估價單放到哪裡去了」 asks WHERE a file is; 放到 made it fill_editor, so a
# lookup was handed to the completion gate as [compose, fill_editor]. A question about
# where something is is never a request to fill an editor.
_ASKS_WHERE_RE = re.compile(r"哪裡|哪裏|哪邊|哪個資料夾|在哪|到哪|放哪|存哪|收到哪")
# Asking for a file to be MADE is not research, however many research nouns it carries:
# 「幫我把這些資料做成 Excel」 was classified research because of 資料.
_MAKES_A_FILE = ("做成", "作成", "存成", "另存成", "匯出", "轉成", "做一份", "做一個", "產出", "生成")
_FILE_KINDS = ("excel", "試算表", "word", "文件檔", "pdf", "簡報", "投影片", "表格", "csv", "ppt", "docx", "xlsx")


def _asks_where(text: str) -> bool:
    """True for 「…放到哪裡去了 / 在哪個資料夾」 — a lookup, not a fill."""
    return bool(_ASKS_WHERE_RE.search(text or ""))


def _makes_a_file(text: str) -> bool:
    """True for 「做成 Excel / 存成 PDF / 做一份簡報」 — a deliverable, not research."""
    body = (text or "").lower()
    return any(w in body for w in _MAKES_A_FILE) and any(k in body for k in _FILE_KINDS)


def _fills_a_folder(text: str) -> bool:
    """Is the destination a place on disk rather than an editor?"""
    body = text or ""
    if any(word in body for word in _EDITOR_WORDS):
        return False
    return any(word in body for word in _NOT_AN_EDITOR)


_PUBLISH = ("發布", "發佈", "發文", "發到", "發出去", "貼出去", "送出", "送出去", "公開",
            "post", "publish", "發吧")
_PUBLISH_COMMAND = (
    "幫我發布", "幫我發佈", "幫我發文", "幫我發到", "幫我發出去", "直接發", "先發文", "繼續發布",
    "現在發", "發布吧", "發佈吧", "發吧", "貼出去", "送出去",
)
_IMMEDIATE_PUBLISH_COMMAND = (
    "直接發", "幫我發出去", "先發文", "繼續發布", "現在發", "發布吧", "發佈吧",
    "發吧", "貼出去", "送出去",
)
_SHORT_CONFIRM_PUBLISH = ("ok", "okay", "好", "可以", "確認", "對", "發", "發吧", "發布", "發佈", "先發文")
# The words of the post are left to 小言: 「文字你幫我寫」, 「內容你想」, 「你幫我寫文案」.
_YOU_WRITE_IT_RE = re.compile(r"(?:文字|內容|文案|說明|字)\s*(?:就)?(?:你|由你)(?:來)?(?:幫我)?(?:寫|想|擬|發揮)"
                              r"|(?:你|由你)(?:來)?(?:幫我)?(?:寫|想|擬)(?:個|一下)?(?:文字|內容|文案|說明)")
_HOLD = ("先不要發", "不要發", "暫停發布", "取消發布", "取消發文", "別發", "不要送出")
# The owner forbidding the post, however it is put: 「只產生草稿，不要發布」, 「先不發」,
# 「不用發出去」, 「別 PO」. A negation right before a posting verb; 發票 / 發生 / 發現 … are
# other words. Wider than _HOLD on purpose: it is read ONLY to keep a post from going out
# (a false positive costs one explicit 「發布」 later), never to route a turn.
_NO_PUBLISH_RE = re.compile(
    r"(?:不|別|勿|甭)\s*(?:要|用|必|准|能|可以|需要)?\s*(?:先|再|急著|馬上|直接|立刻|自己)?\s*"
    r"(?:發(?![票生現胖呆燒財展明芽酵揮抖言音表薪錢達育炎燙光動])|送出|po(?![a-z])|貼出去)",
    re.IGNORECASE)


def forbids_publishing(text: str) -> bool:
    """The owner said this must NOT be published (now). Read before any publish is allowed."""
    t = text or ""
    return _has(t, _HOLD) or bool(_NO_PUBLISH_RE.search(t))


_SCHEDULE = ("排程", "預約", "定時", "明天發", "晚上發", "早上發", "schedule")

_LEGACY_PLATFORM_FACEBOOK = ("FB",)
_LEGACY_RESEARCH: tuple[str, ...] = ()
_LEGACY_DRAFT: tuple[str, ...] = ()
_LEGACY_PUBLISH: tuple[str, ...] = ()
_LEGACY_PREVIEW: tuple[str, ...] = ()
_LEGACY_CANCEL: tuple[str, ...] = ()
_LEGACY_SCHEDULE: tuple[str, ...] = ()


def _norm(text: str) -> str:
    return (text or "").strip().lower().replace("　", " ")


def _has(text: str, words: Iterable[str]) -> bool:
    low = _norm(text)
    return any(_norm(w) in low for w in words if w)


# 「脆」 is what people call Threads (「我要發脆」), and an ordinary word (乾脆 / 酥脆 /
# 香脆 / 脆皮): it names Threads only aimed at - posted to, in, on - or as 脆上 / 脆文 /
# 脆友 / 脆串. 「幫我發脆 一篇房地產相關的文章」 named no platform and was not a post.
_THREADS_CUI_RE = re.compile(
    r"(?<![乾酥香清爽鬆薄])(?:(?:發|po|貼|在|上|到|去|開)\s*(?:一篇|一則|篇|則)?\s*(?:到|在|上)?\s*脆"
    r"(?![皮餅片弱口笛骨梅瓜酥甜爽綠])"
    r"|(?<![乾酥香清爽鬆薄])脆(?:上|文|友|串|\s*(?:發|po|貼)))", re.IGNORECASE)


# 貼文 / 貼圖 / 貼紙 are nouns (「打開FB看最新貼文」, 「三個 IG 貼文標題」); 發貼文 is still 發.
_POSTS_TO_RE = re.compile(r"(?:發|po|貼)(?![現生票展音明燒揮呆抖芽酵言胖財薪錢表了過紙圖文])", re.IGNORECASE)


_PUT_ON_PLATFORM_RE = re.compile(r"把.{0,16}?(?:放|丟|弄|貼|搬|傳)?(?:到|在|去)?\s*"
                                 r"(?:脆|threads|fb|facebook|臉書|ig|instagram|x|推特|line)\s*(?:上面|上去|上|裡)",
                                 re.IGNORECASE)


def detect_platform(text: str) -> str:
    low = _norm(text)
    for name, cues in _PLATFORM_CUES.items():
        if any(_norm(c) in low for c in cues):
            return name
    if _THREADS_CUI_RE.search(text or ""):
        return "threads"
    # Short Latin tokens (fb/ig/x/line) match only on a word boundary, so "Excel"/"online"/
    # "design"/"fbi" never resolve to a platform. A word boundary is not enough for a
    # SINGLE letter, though: 「C:\x\歸位測試」 named X/Twitter as the target platform of a
    # request to tidy a folder, because a backslash is a boundary too. One letter has to
    # be aimed at — 發到 x / 貼到 x / 在 x 上 — to mean a platform.
    for name, toks in _PLATFORM_TOKENS.items():
        for tok in toks:
            token = _norm(tok)
            pattern = r"(?<![a-z0-9])" + re.escape(token) + r"(?![a-z0-9])"
            if len(token) == 1:
                pattern = r"(?:發|貼|po|上傳|分享|轉|在)\s*(?:到|上|文到)?\s*" + pattern
            if re.search(pattern, low):
                return name
    if _has(text, _LEGACY_PLATFORM_FACEBOOK):
        return "facebook"
    return ""


def _has_social_target(text: str, platform: str) -> bool:
    """An EXPLICIT social-post target: a platform, a social-post noun (貼文/PO文/限動…),
    or a social publish verb (發文/貼上去). Generic compose (寫email/寫報告/寫程式) has
    none of these, so it is NOT a post — the post-draft path stays gated behind this."""
    return (bool(platform) or _has(text, _SOCIAL_POST_NOUN)
            or _has(text, _SOCIAL_PUBLISH_VERB))


# 「告訴我我最新一則貼文寫了什麼」 asks what an EXISTING post says. 寫 and 貼文 made it
# a request to draft one: it was answered 「草稿已經整理好了，尚未發布」 with nothing
# read and nothing drafted. Asking what was written is reading, unless the same
# sentence also asks for something to be written (幫我寫 / 寫一篇 / 草稿 …).
_ASKS_WHAT_WAS_WRITTEN_RE = re.compile(
    r"寫(?:了|過|的)?(?:些)?(?:什麼|甚麼|啥|哪些|什麼內容)"
    r"|(?:貼文|發文|po文|動態)(?:的)?內容(?:是)?(?:什麼|甚麼|啥)")
_EXPLICIT_DRAFT = ("幫我寫", "寫一篇", "寫一份", "寫一則", "寫篇", "擬", "草稿", "打稿", "文案", "改寫", "重寫")


# A bare 發布 / 公開 / 送出 in a QUESTION or a lookup is about something else's
# publication: 「幫我查新 iPhone 什麼時候發布」 and 「這篇文章發布在哪個網站」 were read as
# an explicit, already-authorised order to publish. Only a command (幫我發布 / 發吧 …)
# or a plain statement about the owner's own post may authorise.
_ABOUT_A_PUBLICATION_RE = re.compile(
    r"什麼時候|甚麼時候|何時|幾點|哪天|哪一天|哪個|哪裡|哪裏|在哪|多久|有沒有|是否|是不是"
    r"|[嗎呢][？?！!。]?\s*$|[？?]\s*$|(?:查|搜尋|搜|找|看看|看一下)(?:一下)?.{0,12}(?:發布|發佈|公開|送出)"
    r"|(?:發布|發佈)(?:日|日期|時間|會|會議|記錄|紀錄|新聞|消息)"
    r"|已(?:經)?(?:發布|發佈|公開)|(?:公開|發布)(?:資料|資訊|說明|聲明|的資料)")
# Advice or numbers ABOUT posting, when nothing is to be written: 「幫我分析一下Threads發布
# 怎樣才可以增加流量」 and 「我想看我FB發文數據」 were orders to post (replay, 2026-11-07).
# 「幫我寫一篇提高流量的貼文發到脆」 still is one.
_ADVICE_ABOUT_POSTING_RE = re.compile(
    r"分析|怎樣才|怎麼樣才|如何|怎麼(?:發|經營|增加|提高)|策略|技巧|訣竅|建議|"
    r"數據|流量|成效|洞察|表現|觸及|觀看數|瀏覽數")


def _asks_about_a_publication(text: str) -> bool:
    return bool(_ABOUT_A_PUBLICATION_RE.search(text or ""))


# A change to the draft said beside the hold: 「改得口語一點，先不要發」 asks for a new
# version of the draft, and the hold says it must not go out.
_REVISES_A_DRAFT_RE = re.compile(
    r"改得|改短|改長|改成|改一下|改寫|重寫|潤飾|修改|縮短|精簡|口語|加上|加入|刪掉|拿掉|調整|語氣|換個|再短|再長")


def revises_a_draft(text: str) -> bool:
    return bool(_REVISES_A_DRAFT_RE.search(text or ""))


# Putting a file ON a platform is the publish of an upload task: 「把剛剛那支影片上傳到
# YouTube」 named no publish word, so it went to the model as ordinary chat and nothing
# of the publish chain (authorization, completion gate) ran. A how-to question is not
# a request (「怎麼把影片上傳到 YouTube？」).
_UPLOAD_VERB_RE = re.compile(r"上傳|上架|傳上|傳到|放上|發到|po到|PO到|分享到|貼到", re.I)
_HOW_TO_RE = re.compile(r"怎麼|如何|教我|步驟|方法|要怎樣")
UPLOAD_ACTIONS = ["upload_file", "publish", "verify_publication"]
# 「明天晚上八點把影片上傳到 YouTube」: a time to go public is a scheduled publish.
_A_LATER_TIME_RE = re.compile(r"明天|後天|下週|下周|下禮拜|\d{1,2}\s*[點:：]|[一二三四五六七八九十]{1,3}點|排程|預約|定時")

# Who may see it, said in the sentence. 「設成不公開」 is a choice of audience, and its
# 公開 used to read as a publish word on its own.
_VISIBILITY = (
    ("unlisted", re.compile(r"不公開|非公開|unlisted|知道連結|有連結的人", re.I)),
    ("private", re.compile(r"私人|私密|只有我|僅限本人|自己看|private", re.I)),
    ("public", re.compile(r"(?<![不非])公開|public|所有人", re.I)),
)
_VISIBILITY_SETTING_RE = re.compile(r"(?:設成|設為|改成|改為|調成)\s*(?:不公開|非公開|公開|私人|私密)|不公開|非公開")


def visibility_of(text: str) -> str:
    for name, pattern in _VISIBILITY:
        if pattern.search(text or ""):
            return name
    return ""


_EXPLICIT_UPLOAD_RE = re.compile(r"上傳|上架|upload", re.I)
_MEDIA_NOUN_RE = re.compile(
    r"影片|視頻|短片|短影音|影音|video|照片|相片|圖片|封面|檔案|這張|那張|這支|那支|剛剛那支|"
    r"\.(?:mp4|mov|m4v|avi|mkv|jpg|jpeg|png|gif|webp|mp3|wav)", re.I)


def asks_to_upload(text: str) -> bool:
    """「把影片上傳到 YouTube」: a file put ON a named platform, asked for, not asked about.

    發到 / PO到 / 分享到 / 貼到 alone is a post, not an upload: 「幫我寫一篇咖啡店貼文直接
    發到 Facebook」 and 「幫我把這篇發到臉書」 became upload_media, whose completion needs
    a file in an upload field - a text post that went live was reported 「檔案還沒交到
    平台的上傳欄位」 and the model was sent back to press publish again. Only an explicit
    上傳 / 上架, or one of those verbs with a picture / video / file named, is an upload."""
    t = text or ""
    if not (_UPLOAD_VERB_RE.search(t) and detect_platform(t)) or _HOW_TO_RE.search(t):
        return False
    return bool(_EXPLICIT_UPLOAD_RE.search(t) or _MEDIA_NOUN_RE.search(t))


def asks_what_was_written(text: str) -> bool:
    t = text or ""
    return bool(_ASKS_WHAT_WAS_WRITTEN_RE.search(t)) and not _has(t, _EXPLICIT_DRAFT)


# 「幫我寫一段 LINE 訊息跟房東說下個月房租要晚三天繳」 (2026-10-25) was read as a social
# post: the reply said 「草稿…尚未發布」 and the model opened LINE's share page in the
# browser (18 s) for what was a message to one person. A LINE message, private message
# or reply to someone is writing; LINE counts as a place to POST only with post words.
_LINE_POST_WORDS_RE = re.compile(r"貼文|動態|voom|記事本|公告|官方帳號|群發|廣播|發文|po文", re.I)
_MESSAGE_TO_SOMEONE_RE = re.compile(
    r"訊息|私訊|簡訊|回覆|回訊|回他|回她|跟.{1,8}說|告訴.{1,8}|傳給|給.{1,6}(?:的)?(?:訊息|話)")


def _a_message_not_a_post(text: str, platform: str) -> bool:
    return (platform == "line" and bool(_MESSAGE_TO_SOMEONE_RE.search(text))
            and not _LINE_POST_WORDS_RE.search(text))


def classify(text: str, *, has_pending_content: bool = False) -> dict[str, Any]:
    t = text or ""
    platform = detect_platform(t)
    if _a_message_not_a_post(t, platform):
        platform = ""

    has_research = _has(t, _RESEARCH) or _has(t, _LEGACY_RESEARCH)
    if has_research:
        # 「你除了查資料還會什麼」 names research as one of the things 小言 does; it does not
        # ask for any (it was looked up on the web and answered with other products'
        # feature lists, 2026-11-11).
        from app.agent import capability_inquiry

        has_research = not (capability_inquiry.is_about_abilities(t)
                            or capability_inquiry.is_general_question(t))
    has_weak_content = _has(t, _WEAK_CONTENT_NOUN)
    has_report = _has(t, _REPORT)
    has_compose_action = _has(t, _COMPOSE_ACTION) or _has(t, _LEGACY_DRAFT)
    social_target = _has_social_target(t, platform)
    # HARD GATE: a post draft needs a compose ACTION (寫/擬/做一篇…) AND a social TARGET
    # (platform / 貼文 / 發文…). Generic compose (寫email/寫報告/寫程式) or a bare review
    # word (確認/給我看) is NOT a post — it stays a general task / query.
    has_draft = has_compose_action and social_target and not asks_what_was_written(t)
    has_draft_request = _has(t, _DRAFT_REQUEST) or _has(t, _LEGACY_DRAFT)
    has_preview = _has(t, _PREVIEW) or _has(t, _LEGACY_PREVIEW)
    has_conditional = _has(t, _CONDITIONAL)
    # Decided once, here, rather than at each branch that reads it: 「放進」 is a fill
    # only when the destination is an editor.
    has_fill = _has(t, _FILL) and not _fills_a_folder(t) and not _asks_where(t)
    has_publish = (_has(_VISIBILITY_SETTING_RE.sub("", t), _PUBLISH) or _has(t, _LEGACY_PUBLISH))
    # 發 / PO / 貼 aimed at a named platform is posting there: 「幫我發 IG」, 「發一篇到
    # Threads」, 「幫我發推特」, 「在脆發一篇」 were platform-only, not posts. Not 發現 /
    # 發生 / 發票 …, and not 發了 / 發過 (asking what was posted).
    if not has_publish and platform and _POSTS_TO_RE.search(t):
        has_publish = True
    # 「把那個脆上面」 (speech dropped the 發到): something put ON a named platform is a
    # post there; it was read as nothing, and the 「幫我發布」 after it ran without the
    # publish checks (owner's log, 2026-11-05).
    if not has_publish and platform and _PUT_ON_PLATFORM_RE.search(t) and not _asks_where(t):
        has_publish = True
    has_publish_command = _has(t, _PUBLISH_COMMAND)
    if has_publish and not has_publish_command and (
            _asks_about_a_publication(t) or (_ADVICE_ABOUT_POSTING_RE.search(t) and not has_compose_action)):
        has_publish = False
    has_immediate_publish_command = _has(t, _IMMEDIATE_PUBLISH_COMMAND)
    has_hold = _has(t, _HOLD) or _has(t, _LEGACY_CANCEL)
    has_schedule = _has(t, _SCHEDULE) or _has(t, _LEGACY_SCHEDULE)

    # A short OK/發布 after a stored draft means publish that exact pending draft.
    if has_pending_content and _norm(t) in {_norm(w) for w in _SHORT_CONFIRM_PUBLISH}:
        return _result(PUBLISH, intent="publish_content", source_text=t,
                       explicit_publish=True, platform=platform)

    # Hold/cancel only cancels a pending publish. If the user is asking for a draft
    # and says "先不要發", that is a draft-only task, not a cancellation.
    if has_hold:
        if has_draft and not has_fill and not has_pending_content:
            return _result(DRAFT_CONTENT, intent="draft_only", platform=platform)
        if has_fill and (has_draft or social_target or platform) and not has_pending_content:
            # 「寫一篇貼文，放進發文框就好，先不要發」: fill the composer and stop before the
            # press - the owner presses. It was read as a cancellation, so nothing was written.
            out = _result(FILL_EDITOR, intent="fill_editor_owner_presses", platform=platform)
            out["publish_authorization"] = {"explicit": False, "revoke": True, "source_text": t,
                                            "confirmation_required": False}
            return out
        if revises_a_draft(t) and not has_fill:
            # The draft is rewritten and shown; any publish waiting on it is withdrawn.
            out = _result(DRAFT_CONTENT, intent="revise_draft", platform=platform)
            out["publish_authorization"] = {"explicit": False, "revoke": True, "source_text": t,
                                            "confirmation_required": False}
            return out
        return _result(CANCEL, source_text=t, explicit_publish=False, platform=platform)

    if asks_to_upload(t) and not has_fill:
        has_schedule = has_schedule or bool(_A_LATER_TIME_RE.search(t))
        level = SCHEDULE if has_schedule else PUBLISH
        out = _result(level, intent="upload_media", source_text=t, explicit_publish=True,
                      platform=platform)
        out["requested_actions"] = (["upload_file", "schedule", "verify_schedule"] if has_schedule
                                    else list(UPLOAD_ACTIONS))
        out["visibility"] = visibility_of(t)
        return out

    if has_schedule:
        return _result(SCHEDULE, intent="schedule_content", source_text=t,
                       explicit_publish=has_publish or has_publish_command, platform=platform)

    # "先打草稿 / 我說 OK 再發" must stop in Xiaoyan's chat UI with a visible
    # content card. It is not authorization to open FB or click Publish now.
    # 'OK再發' (_CONDITIONAL) implies a publish-after-approval flow, so it stays a
    # preview on its own; the plain 'has_preview + has_publish' clause still needs a
    # social target so "給我看然後公開資料" is not mistaken for a post.
    if has_conditional or (has_preview and has_publish and not has_publish_command
                           and social_target):
        intent = "research_and_draft_for_review" if has_research else "draft_for_review"
        return _result(PREVIEW, intent=intent, publish_after_approval=True, platform=platform)

    # A bare review word (給我看/先看/確認/過目/預覽) is a draft PREVIEW only when there is
    # an explicit social target OR an existing pending draft to review. Otherwise it is
    # "show me the result / confirm the flow" — a general task, never a post draft.
    if has_preview and not has_publish_command and (social_target or has_pending_content):
        return _result(PREVIEW, intent="draft_for_review", platform=platform)

    # "幫我發文...打一份稿" means prepare a post draft unless the user uses an
    # immediate command such as "直接發" / "發吧".
    if has_draft_request and has_publish_command and not has_immediate_publish_command and not has_fill:
        intent = "research_and_draft" if has_research else "social_post_draft"
        return _result(DRAFT_CONTENT, intent=intent, platform=platform)

    if has_fill and not has_publish_command:
        return _result(FILL_EDITOR, intent="fill_editor", platform=platform)

    # 「發一張照片…文字你幫我寫」: the words of a post being published are left to 小言, which
    # does not make it a draft (it was shown in the chat and never posted). The press still
    # asks the owner, with the post on screen.
    leaves_the_words = bool(has_publish and platform and _YOU_WRITE_IT_RE.search(t))
    if has_immediate_publish_command or (has_publish_command and not has_draft_request) \
            or (has_publish and (not has_draft or leaves_the_words) and not has_preview):
        intent = "research_write_and_publish" if has_research or has_draft else "publish_content"
        return _result(PUBLISH, intent=intent, source_text=t,
                       explicit_publish=True, platform=platform)

    if has_draft:
        intent = "research_and_draft" if has_research else "draft_content"
        if platform:
            intent = "social_post_draft"
        return _result(DRAFT_CONTENT, intent=intent, platform=platform)

    # Report / query request (查X → 告訴我內容 / 報給我 / 講重點): the user wants the
    # information reported back, not a post drafted. Route to a research/query task (the
    # tool loop then uses web_search → web_fetch → report). Guarded so it never steals a
    # real draft / fill / publish task (those returned above).
    if has_report and (has_research or has_weak_content) \
            and not has_draft and not has_fill \
            and not has_publish and not has_publish_command:
        return _result(RESEARCH_ONLY, intent="report", platform=platform)

    if has_research and not _makes_a_file(t):
        return _result(RESEARCH_ONLY, intent="research", platform=platform)

    return {"level": None, "intent": None, "requested_actions": [],
            "publish_authorization": None, "source_text": "",
            "publish_after_approval": False, "target_platform": "",
            "action_stage": "", "publish_authorized": False}


def _result(level: str, *, intent: str | None = None, source_text: str = "",
            explicit_publish: bool = False, publish_after_approval: bool = False,
            platform: str = "") -> dict[str, Any]:
    actions = list(_ACTIONS.get(level, []))
    if intent in {"research_and_draft_for_review", "research_and_draft"} and "research" not in actions:
        actions = ["research"] + actions

    auth = None
    if level in (PUBLISH, SCHEDULE):
        auth = {"explicit": bool(explicit_publish), "source_text": source_text,
                "scope": "this_content_only",
                "confirmation_required": not bool(explicit_publish)}
    elif level == PREVIEW:
        auth = {"explicit": False, "confirmation_required": True,
                "scope": "review_only", "review_required": True}
    elif level == CANCEL:
        auth = {"explicit": False, "revoke": True, "source_text": source_text,
                "confirmation_required": False}

    stage = {
        RESEARCH_ONLY: "research",
        DRAFT_CONTENT: "draft_preview",
        FILL_EDITOR: "fill_editor",
        PREVIEW: "draft_preview",
        PUBLISH: "confirm_publish",
        SCHEDULE: "schedule",
        CANCEL: "cancel",
    }.get(level, "")

    return {"level": level, "intent": intent or level, "requested_actions": actions,
            "publish_authorization": auth, "source_text": source_text,
            "publish_after_approval": bool(publish_after_approval),
            "target_platform": platform, "action_stage": stage,
            "publish_authorized": level in (PUBLISH, SCHEDULE) and bool(explicit_publish)}
