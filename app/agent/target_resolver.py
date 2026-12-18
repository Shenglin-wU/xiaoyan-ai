"""Target / site resolver (通用 Web Agent §一).

A generic, site-agnostic helper that answers, for ANY user intent: what kind of target
is this, and (for a web app) which site should be opened FIRST. It composes the
existing publish_intent.detect_platform — no per-site flow, only a small DATA catalog
of well-known sites' entry URLs (opening a site is not a per-site flow; clicking a
hard-coded selector/coordinate would be — and there is none here).

target_type:
  web_app     — task needs an external website / web app (FB / YouTube / Gmail / LINE /
                Google / Maps / 實價登錄 / gov sites / web back-office / forms).
  local_app   — a local desktop application (Notepad / calculator / Explorer …).
  backend_api — only when a real, authorized, verifiable connector exists (none by
                default → effectively never; the strategy enforces UI-first otherwise).
  pure_chat   — conversation / Q&A that needs no external action.

The rule the strategy enforces: for web_app, OPEN OR SWITCH to the site FIRST, then
observe — never a backend "fantasy" flow before the page is even open.
"""

from __future__ import annotations

import re

from typing import Any, Optional

from app.agent import publish_intent

WEB_APP = "web_app"
LOCAL_APP = "local_app"
BACKEND_API = "backend_api"
PURE_CHAT = "pure_chat"

# Generic site catalog: site key -> (entry url, platform, default task_type, keywords).
# Data only — entry URLs, NOT selectors or coordinates.
# The entry URL comes from site_catalog (the one copy); the keywords are this
# module's own — they recognise which site a TASK is about, not what to open.
from app.agent.site_catalog import URLS as _URL  # noqa: E402

_SITES = {
    "facebook": (_URL["facebook"], "facebook", "social_post",
                 ("facebook", "fb", "臉書")),
    "instagram": (_URL["instagram"], "instagram", "social_post",
                  ("instagram", "ig", "限動")),
    "threads": (_URL["threads"], "threads", "social_post", ("threads", "脆")),
    "youtube": (_URL["youtube"], "youtube", "play_media",
                ("youtube", "yt", "油管")),
    "gmail": (_URL["gmail"], "gmail", "compose_email",
              ("gmail", "google 信箱", "google信箱", "谷歌信箱")),
    "line": (_URL["line"], "line", "send_message", ("line web", "line 網頁", "line網頁", "line網站", "line 網站")),
    "591": (_URL["591"], "591", "listing_submit",
            ("591", "五九一", "591上架", "591刊登", "591物件", "租屋網", "售屋網")),
    "google_maps": (_URL["google_maps"], "google", "maps_query",
                    ("google map", "google 地圖", "google地圖", "谷歌地圖", "maps")),
    "google": (_URL["google"], "google", "web_query",
               ("google 搜尋", "google搜尋", "谷歌")),
    "real_price": (_URL["real_price"], "real_price", "real_price_query",
                   ("實價登錄", "實價查詢", "lvr", "不動產成交", "內政部實價")),
}

# Keyword cues that a task touches an external website even without a named site.
_WEB_CUES = ("發文", "發佈", "發布", "貼文", "寫信", "寄信", "郵件", "傳訊息", "查詢",
             "查一下", "搜尋", "查", "登入", "下單", "報名", "表單", "後台", "網站",
             "網頁", "上傳", "預約", "掛號", "訂位", "訂票", "地圖", "導航", "play",
             "open", "search", "post", "publish", "send")
# Local desktop application cues.
_LOCAL_CUES = ("記事本", "小算盤", "計算機", "檔案總管", "本機檔案", "桌面", "資料夾",
               "螢幕截圖", "截圖", "notepad", "calculator", "explorer", "本機")
# Pure-chat cues (greetings / capability questions / opinions).
_CHAT_CUES = ("你好", "嗨", "哈囉", "你是誰", "你能做什麼", "謝謝", "怎麼樣", "為什麼",
              "你覺得", "聊聊", "幫我想", "解釋", "什麼是")


def _has(text: str, words) -> bool:
    t = (text or "")
    low = t.lower()
    return any((w in t) or (w.lower() in low) for w in words)


def detect_site(text: str) -> Optional[str]:
    """Best-effort site key from the utterance (named site or explicit URL)."""
    t = (text or "")
    low = t.lower()
    for key, (_url, _plat, _tt, kws) in _SITES.items():
        if any((k in t) or (k.lower() in low) for k in kws):
            return key
    # explicit URL host
    if "http" in low or "www." in low or ".com" in low or ".gov" in low:
        for key, (url, *_rest) in _SITES.items():
            host = url.split("://", 1)[-1].split("/", 1)[0]
            if host.replace("www.", "") in low:
                return key
    return None


_WHAT_IT_IS_RE = re.compile(r"什麼是|是什麼|甚麼是|是甚麼|解釋|的意思|是指|什麼意思|介紹一下|說明一下|有什麼用|用途|差別|差異|原理")
_GO_THERE_RE = re.compile(r"打開|開啟|幫我查|查一下|查查|上去|進去|登入|搜尋")


def _asks_what_it_is(text: str) -> bool:
    t = text or ""
    return bool(_WHAT_IT_IS_RE.search(t)) and not _GO_THERE_RE.search(t)


# 「你可以幫我把實價登錄做成PPT嗎」 / 「你剛剛查的實價登錄幫我做成簡報」 (installed log,
# 2026-11-10): the site is what the FILE is about - the numbers were already in the
# conversation - and the official query form was run for 90 seconds, twice, with no
# file made. A site is somewhere to go only when the sentence asks to look something up.
_LOOKS_IT_UP_RE = re.compile(r"查|搜尋|找|打開|開啟|上去|進去|登入|去(?!年|掉|除)")
_ALREADY_LOOKED_UP_RE = re.compile(
    r"(?:剛剛|剛才|上面|前面|之前|先前|你)(?:幫我)?(?:查|找|搜尋?|整理|列|說|講|提)(?:到|過|出來)?的")


def _is_what_a_file_is_about(text: str) -> bool:
    t = text or ""
    if not publish_intent._makes_a_file(t):
        return False
    return bool(_ALREADY_LOOKED_UP_RE.search(t)) or not _LOOKS_IT_UP_RE.search(t)


def resolve(text: str, context: Optional[dict] = None) -> dict[str, Any]:
    """Return a structured target resolution (pure; the LLM stays the decision maker)."""
    t = text or ""
    pub = publish_intent.classify(t)
    platform = pub.get("target_platform") or publish_intent.detect_platform(t)
    # LINE's website is a target only when it is named (「LINE 網頁」): line.me cannot send a
    # personal message, the LINE app on this computer does. 「幫我寫一個跟主管請假的 line 訊息」
    # opened line.me in the owner's Chrome before writing anything (accuracy benchmark,
    # 2026-11-09).
    site = detect_site(t) or (platform if platform in _SITES and platform not in _NAMED_ONLY else None)
    if site and (_asks_what_it_is(t) or _is_what_a_file_is_about(t)):
        # 「用一句話解釋什麼是實價登錄」 opened the official site and ran the query form
        # (accuracy benchmark, 2026-11-07): naming a site in a question about what it IS
        # is not a request to go there.
        site = None
        platform = None if platform in _SITES else platform

    # web_app if a known site is named, a platform is detected, or a web cue is present.
    is_web = bool(site) or bool(platform) or _has(t, _WEB_CUES)
    is_local = _has(t, _LOCAL_CUES) and not site
    is_chat = (not is_web and not is_local) or (_has(t, _CHAT_CUES) and not site and not platform)

    if site:
        url, plat, _default_task_type, _ = _SITES[site]
        platform = platform or plat
        # A named platform identifies the target, not the requested action.
        # Derive the task from explicit verbs so mentioning FB as an already-used
        # option cannot silently become a social-post operation.
        task_type = _infer_task_type(t, pub, platform)
    else:
        url, task_type = "", _infer_task_type(t, pub, platform)

    if is_web and (site or platform or _has(t, _WEB_CUES)):
        target_type = WEB_APP
    elif is_local:
        target_type = LOCAL_APP
    else:
        target_type = PURE_CHAT

    draft_needed = pub.get("level") in (publish_intent.DRAFT_CONTENT, publish_intent.PREVIEW,
                                        publish_intent.FILL_EDITOR, publish_intent.PUBLISH)
    action_stage, pending_after = _action_stage(pub, target_type, task_type)
    return {
        "target_type": target_type,
        "platform": platform or "",
        "task_type": task_type,
        "target_site": site or "",
        "target_url": url,
        # open_target_first now depends on action_stage, NOT just target_type: a draft
        # preview must not open the site (通用 Web Agent §一).
        "open_target_first": action_stage in _WEB_FIRST_STAGES,
        "action_stage": action_stage,
        "pending_after_approval_action": pending_after,
        "draft_needed": bool(draft_needed),
        "publish_authorized": bool(pub.get("publish_authorized")),
        "content_task_level": pub.get("level"),
        "source_text": t[:80],
    }


# Action stages that justify opening/operating the site immediately.
DRAFT_PREVIEW_ONLY = "draft_preview_only"
FILL_EDITOR_ONLY = "fill_editor_only"
PUBLISH_REQUEST = "publish_request"
WEB_QUERY = "web_query"
MEDIA_PLAY = "media_play"
LOCAL_STAGE = "local"
PURE_CHAT_STAGE = "pure_chat"
# Stages that the router hard-preflights (open the site first). play_media is NOT here:
# it keeps its proven media flow (media_task_flow opens/plays YouTube in the loop).
_WEB_FIRST_STAGES = (FILL_EDITOR_ONLY, PUBLISH_REQUEST, WEB_QUERY)


def _action_stage(pub: dict, target_type: str, task_type: str = "") -> tuple[str, str]:
    """Map the content/publish level to an action stage + any pending-after-approval
    action. A conditional "OK 再發" draft is preview-only NOW but records that the
    later OK should fill-then-confirm (通用 Web Agent §一/§二)."""
    # play_media keeps its existing media flow — not a hard web-preflight stage.
    if task_type == "play_media" and not pub.get("level"):
        return MEDIA_PLAY, ""
    level = pub.get("level")
    if level == publish_intent.PREVIEW:
        if pub.get("publish_after_approval"):
            return DRAFT_PREVIEW_ONLY, "fill_then_confirm_commit"
        return DRAFT_PREVIEW_ONLY, ""
    if level == publish_intent.DRAFT_CONTENT:
        return DRAFT_PREVIEW_ONLY, ""
    if level == publish_intent.FILL_EDITOR:
        return FILL_EDITOR_ONLY, ""
    if level in (publish_intent.PUBLISH, publish_intent.SCHEDULE):
        return PUBLISH_REQUEST, ""
    # no content level: a web query/search/media task opens the site; else chat/local.
    if target_type == WEB_APP:
        return WEB_QUERY, ""
    if target_type == LOCAL_APP:
        return LOCAL_STAGE, ""
    return PURE_CHAT_STAGE, ""


def url_for(platform_or_site: str) -> str:
    """Entry URL for a known platform/site key, or "" if unknown."""
    key = platform_or_site or ""
    if key in _SITES:
        return _SITES[key][0]
    for k, (url, plat, *_rest) in _SITES.items():
        if plat == key:
            return url
    return ""


# Sites that are a target only when named as a website, never from the platform alone.
_NAMED_ONLY = ("line",)
_WRITES_A_MESSAGE_RE = re.compile(r"寫|擬|草稿|想一[個則段句]|改一下|潤飾|怎麼回")
_SENDS_A_MESSAGE_RE = re.compile(r"傳(?:給|送|過去|出去)?|送出|發給|寄給|回覆給|幫我回|回給")


def _infer_task_type(text: str, pub: dict, platform: str) -> str:
    # Research is not posting. 「幫我打開 youtube 我要看最新房地產新聞」 is research_only
    # (最新 / 新聞) with YouTube named, and became social_post - whose wall forbids media,
    # so the playback check was refused and the turn wandered (owner, 2026-10-15).
    level = pub.get("level")
    if level and level != publish_intent.RESEARCH_ONLY:
        return "social_post" if platform else "content_task"
    from app.agent import media_intent

    if media_intent.works_on_a_video(text):
        return "general"
    if platform == "youtube" and _has(text, ("看", "聽", "播", "watch")):
        return "play_media"
    if (platform == "real_price" or _has(text, ("實價登錄", "實價查詢", "lvr", "real_price")))             and not _asks_what_it_is(text) and not _is_what_a_file_is_about(text):
        return "real_price_query"
    if _has(text, ("上架物件", "刊登物件", "刊登房屋", "上架房屋")):
        return "listing_submit"
    if _has(text, ("播放", "播一", "放一首", "音樂", "歌", "影片", "play")):
        return "play_media"
    if _has(text, ("寫信", "寄信", "郵件", "email")):
        return "compose_email"
    if _has(text, ("傳訊息", "訊息", "傳 line", "傳line")):
        # Writing a message is writing; the owner sends it. Only a send verb operates an app.
        if _WRITES_A_MESSAGE_RE.search(text) and not _SENDS_A_MESSAGE_RE.search(text):
            return "content_task"
        return "send_message"
    if _has(text, ("地圖", "導航", "maps", "怎麼去")):
        return "maps_query"
    if _has(text, ("表單", "報名", "下單", "掛號", "訂位", "訂票")):
        return "form_fill"
    if platform and _has(text, ("打開", "開啟", "前往", "進入", "open")):
        return "browser_operation"
    if _has(text, ("查", "搜尋", "search")):
        return "web_query"
    return "general"
