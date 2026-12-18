"""Goal Normalizer — turn a fuzzy user instruction into a structured goal with a
selection policy and success conditions, plus a clarify decision.

This is a site-agnostic heuristic layer that gives the LLM structured defaults
(policy, success conditions, ambiguity). The LLM remains the decision maker; it
may override via tools. There is NO per-site flow here.
"""

from __future__ import annotations

import re
from typing import Any, Optional

# Intent keyword sets (zh + en).
_MEDIA = ("播放", "播", "聽", "音樂", "歌", "歌曲", "影片", "video", "music", "song",
          "play", "watch", "mv", "podcast", "聽歌")
_SEARCH = ("搜尋", "搜索", "查", "找", "search", "find", "look up", "查詢")
_OPEN_APP = ("打開", "開啟", "開", "啟動", "open", "launch")
_APP_NAMES = ("記事本", "notepad", "小算盤", "calculator", "小畫家", "paint", "檔案總管",
              "explorer", "word", "excel", "powerpoint", "瀏覽器", "chrome", "edge",
              "line")
_DELETE = ("刪除", "刪掉", "刪", "清除", "清空", "移除", "格式化", "delete", "remove",
           "uninstall", "解除安裝")
_RISKY = ("付款", "購買", "下單", "結帳", "支付", "pay", "purchase", "checkout", "buy",
          "登入", "login", "sign in", "發布", "publish", "送出表單", "submit", "寄出", "send email")

# Command/polite prefixes stripped to derive a clean search query.
_STRIP = ("幫我", "請", "麻煩", "可以", "我要", "我想", "幫忙", "去", "到",
          "打開", "開啟", "啟動", "播放", "搜尋", "搜索", "查一下", "查詢", "幫我打開",
          "please", "can you", "open", "play", "search", "find")
# Platform words removed from the query (generic, not a per-site flow).
_PLATFORMS = ("youtube", "google", "bilibili", "spotify", "netflix", "yahoo", "bing",
              "facebook", "instagram", "ptt", "蝦皮", "momo")


# Verbs that ask for something to be played, watched or listened to. _MEDIA above
# mixes these with plain nouns (影片 / 音樂 / 歌), and three modules each decided
# 「this is a play request」 from the nouns: 「幫我把這支影片轉成 GIF」 became 播放一個
# 相關的媒體 in understanding, the degraded fallback opened YouTube on the same
# reading, and the goal hint told the model to go and play something. One predicate,
# here, used by all three.
# 想看 / 要看 alone is not watching: 「告訴我最新一則貼文寫了什麼（只要看…）」,
# 「幫我打電話給房東說我明天要看房」 and 「打開FB的數據，我想看」 were told to finish
# with a video playing (replay of the owner's requests, 2026-11-07). Watching needs
# something watchable, or a video site.
_PLAY_VERBS = ("播放", "播一", "播首", "播個", "播些", "放一首", "放首", "放音樂", "放歌", "放影片",
               "想聽", "要聽", "聽音樂", "聽歌", "收看", "收聽", "來點音樂", "來首")
_WATCH_RE = re.compile(r"[看聽]\s*(?:一下)?\s*(?:youtube|影片|音樂|歌|mv|直播|podcast)"
                       r"|(?:想|要)看.{0,12}(?:影片|直播|電影|節目|mv|卡通|動畫|影集|劇|音樂|歌|podcast)", re.I)
_VIDEO_SITE_RE = re.compile(r"youtube|(?<![a-z])yt(?![a-z])|抖音|tiktok|netflix|bilibili|b站|twitch|愛奇藝|youtube\s*music", re.I)
_PLAY_EN_RE = re.compile(r"\b(?:play|watch|listen)\b", re.I)
# Doing something TO a video is not watching it.
_EDIT_VERBS = ("轉成", "轉檔", "轉換", "轉為", "剪輯", "剪接", "剪成", "剪短", "剪掉",
               "壓縮", "裁切", "裁剪", "合併", "加字幕", "上字幕", "配字幕", "去背",
               "做成", "上傳", "下載", "編輯", "調整大小", "改格式")


def asks_to_play(text: str) -> bool:
    """Is this a request to play, watch or listen to something?"""
    raw = text or ""
    if any(v in raw for v in _EDIT_VERBS):
        return False
    return bool(any(v in raw for v in _PLAY_VERBS)
                or _WATCH_RE.search(raw) or _PLAY_EN_RE.search(raw)
                or (_VIDEO_SITE_RE.search(raw) and re.search(r"[播看聽]", raw)))


# 開 inside another word is not opening: 「跟王經理開會」, 「咖啡店開幕的海報」, 「短影片
# 開場白」 became open requests with a browser on hand (replay, 2026-11-07).
_NOT_OPENING_RE = re.compile(
    r"開(?:會|幕|場|始|心|車|發|票|放|工|學|課|店|賣|價|戶|刀|銷|支|關|玩笑|朗|口|箱|業|立|庭|戰|除|導|拓|"
    r"花|示|跑|飯|伙|單|出|張|頭|端|闊|通(?!知)|機|水|燈|冷氣|暖氣)|公開|離開|分開|展開|召開|避開|拉開|切開|打開心")


def asks_to_open(text: str) -> bool:
    """Does the sentence ask to open something (a program, a site, a file)?"""
    t = _NOT_OPENING_RE.sub("", (text or "").lower())
    return any(w in t for w in _OPEN_APP)


def _has(text: str, words) -> bool:
    t = text.lower()
    return any(w in t for w in words)


def _clean_query(text: str) -> str:
    q = text.strip()
    low = q.lower()
    for w in sorted(_STRIP, key=len, reverse=True):
        low2 = q.lower()
        idx = low2.find(w)
        if idx != -1:
            q = (q[:idx] + q[idx + len(w):]).strip()
    # remove platform words (token-ish)
    for p in _PLATFORMS:
        q = re.sub(p, "", q, flags=re.IGNORECASE)
    q = re.sub(r"\s+", " ", q).strip(" ，,。.的把幫")
    return q


def normalize(text: str, context: Optional[dict] = None,
              page_state: Optional[dict] = None) -> dict[str, Any]:
    text = text or ""
    domain = "browser"
    goal_type = "general"
    selection_policy: dict[str, Any] = {}
    success_conditions: list[str] = []
    ambiguity = "low"
    clarify = False

    if _has(text, _DELETE):
        goal_type, domain = "delete_files", "file"
        ambiguity, clarify = "high", True
        success_conditions = ["target_set_confirmed", "deletion_done"]
        selection_policy = {"require_confirmation": True, "show_target_list": True}
    elif asks_to_play(text):
        goal_type, domain = "play_relevant_media", "browser"
        ambiguity = "medium"
        selection_policy = {
            "exclude_ads": True, "exclude_sponsored": True, "prefer_visible": True,
            "prefer_video": True, "prefer_watch_page": True, "allow_playlist": True,
            "choose_best_relevant": True,
        }
        success_conditions = ["page_is_media_page", "media_is_playing"]
    elif asks_to_open(text) and _has(text, _APP_NAMES) and not _has(text, _PLATFORMS):
        goal_type, domain = "open_app", "desktop"
        ambiguity = "low"
        success_conditions = ["app_window_present"]
    elif _has(text, _SEARCH) or asks_to_open(text) or _has(text, _PLATFORMS):
        goal_type, domain = "open_result", "browser"
        ambiguity = "medium"
        selection_policy = {
            "exclude_ads": True, "exclude_sponsored": True, "prefer_visible": True,
            "prefer_natural_result": True, "choose_best_relevant": True,
        }
        success_conditions = ["page_changed_to_result"]
    else:
        goal_type = "chat_or_unknown"
        ambiguity = "low"

    if _has(text, _RISKY):
        ambiguity, clarify = "high", True
        selection_policy["require_confirmation"] = True

    query = _clean_query(text) if domain == "browser" else ""

    return {
        "goal_type": goal_type,
        "target_domain": domain,
        "search_query": query,
        "selection_policy": selection_policy,
        "success_conditions": success_conditions,
        "ambiguity_level": ambiguity,
        "clarification_required": clarify,
        "original_text": text,
    }


_CLOSE_GAP = 0.1
_LOW_CONFIDENCE = 0.35


def should_clarify(goal: dict, candidates: Optional[list[dict]] = None,
                   risk: str = "low") -> dict[str, Any]:
    """Decide whether to ask the user first. Returns {clarify, reason}.

    Autonomous when the goal is clear and a reasonable default exists; clarify
    when irreversible/risky, when the top two candidates are close AND materially
    different, or when confidence is too low with no sensible default.
    """
    candidates = candidates or []
    if goal.get("clarification_required") or risk == "high":
        return {"clarify": True, "reason": "high_risk_or_irreversible"}
    if not candidates:
        # No candidates yet isn't itself a reason to ask — let the agent search.
        return {"clarify": False, "reason": "no_candidates_yet"}

    scored = sorted(candidates, key=lambda c: c.get("score", 0), reverse=True)
    top = scored[0].get("score", 0)
    if top < _LOW_CONFIDENCE and not goal.get("selection_policy", {}).get("choose_best_relevant"):
        return {"clarify": True, "reason": "low_confidence_no_default"}
    if len(scored) >= 2:
        gap = top - scored[1].get("score", 0)
        materially_different = scored[0].get("href") and scored[1].get("href") \
            and scored[0].get("href") != scored[1].get("href")
        if gap < _CLOSE_GAP and materially_different and top < 0.7:
            return {"clarify": True, "reason": "top_two_close_and_different"}
    return {"clarify": False, "reason": "confident_default"}
