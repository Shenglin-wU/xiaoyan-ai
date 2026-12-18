"""Generic candidate classifier — turn raw page candidates into SEMANTIC roles for
ANY interactive site (compose box, search box, send/submit/publish button, …).

100% site-agnostic: classification is by accessible role + generic label keywords +
element shape. A SiteProfile only *weights* the result with extra label keywords; the
core never hard-codes a site, a selector, or a coordinate. The high-risk commit
control is ALWAYS marked never-auto-clickable; feed/ad items are never preferred.

Semantic types (generic):
  composer_trigger / editable_area / commit_action / cancel_button /
  navigation / ad_or_feed_item / irrelevant

`commit_action` replaces the old FB-only "publish_button": it is the generic
high-risk submit (publish / send / search-submit / form-submit / …).
"""

from __future__ import annotations

from typing import Any, Optional

from app.browser.site_profiles import GENERIC, SiteProfile

COMPOSER_TRIGGER = "composer_trigger"
EDITABLE_AREA = "editable_area"
COMMIT_ACTION = "commit_action"
CANCEL_BUTTON = "cancel_button"
NAVIGATION = "navigation"
AD_OR_FEED = "ad_or_feed_item"
IRRELEVANT = "irrelevant"

# Back-compat alias (the old name some callers/tests used).
PUBLISH_BUTTON = COMMIT_ACTION

# Generic base keywords shared by every site (the profile adds more).
_BASE_TRIGGER = ("撰寫", "建立", "新增", "新訊息", "compose", "create", "new", "write",
                 "start a post", "create post")
_BASE_COMMIT = ("送出", "提交", "確定送出", "submit", "post", "publish", "send", "傳送",
                "發佈", "發布", "搜尋", "search")
_BASE_CANCEL = ("取消", "關閉", "捨棄", "放棄", "cancel", "close", "discard")
_BASE_NAV = ("首頁", "home", "通知", "notifications", "個人檔案", "profile", "選單", "menu",
             "設定", "settings", "登出", "log out")
_BASE_FEED = ("贊助", "sponsored", "廣告", "讚", "like", "留言", "comment", "更多",
              "see more", "追蹤", "follow", "小時", "分鐘前", "天前")
# A whole page/document is not a text target. Rich editors that expose role=document
# must also expose contenteditable=True before we treat them as writable; otherwise
# the agent will type/paste into the page body instead of the composer.
_EDITABLE_ROLES = ("textbox", "edit", "combobox", "searchbox")
_FACEBOOK_MESSAGE_WORDS = ("發訊息", "新消息", "新訊息", "訊息", "聊天",
                           "messenger", "new message", "new chat", "message", "chat")
# A search box is editable but NOT a compose target unless the profile says so.
_SEARCH_WORDS = ("搜尋", "search", "查詢", "find")


def _has(label: str, words) -> bool:
    if not words:
        return False
    low = (label or "").lower()
    return any((w in (label or "")) or (w.lower() in low) for w in words)


def classify_candidate(*, role: str = "", label: str = "", contenteditable: bool = False,
                       in_dialog: bool = False, profile: Optional[SiteProfile] = None) -> dict[str, Any]:
    """Return {semantic_type, risk, probe_allowed} for one candidate, weighted by an
    optional SiteProfile (extra keywords only)."""
    p = profile or GENERIC
    role = (role or "").lower()
    label = label or ""
    trigger_words = _BASE_TRIGGER + tuple(p.trigger_hints)
    commit_words = _BASE_COMMIT + tuple(p.commit_hints)
    cancel_words = _BASE_CANCEL + tuple(p.cancel_hints)
    nav_words = _BASE_NAV + tuple(p.nav_hints)
    feed_words = _BASE_FEED + tuple(p.feed_hints)
    editable_words = tuple(p.editable_hints)

    # Facebook message controls open chat/Messenger, not the post composer.
    if p.platform == "facebook" and _has(label, _FACEBOOK_MESSAGE_WORDS):
        return {"semantic_type": NAVIGATION, "risk": "low", "probe_allowed": False}

    # If the element is already a real text/editable control and matches an editable
    # hint, it is the editor, not the trigger. This matters on IG/Threads/X where the
    # editor placeholder can reuse words that also look like "create/post" cues.
    is_text_control = contenteditable or role in _EDITABLE_ROLES
    is_search = _has(label, _SEARCH_WORDS) and not _has(label, editable_words)
    if is_text_control and _has(label, trigger_words) and not is_search:
        return {"semantic_type": EDITABLE_AREA, "risk": "low", "probe_allowed": True}
    if is_text_control and _has(label, editable_words) and not is_search:
        return {"semantic_type": EDITABLE_AREA, "risk": "low", "probe_allowed": True}

    # 1) composer trigger — checked BEFORE commit so a composite like "Create post" /
    # "發佈貼文" (which contains a commit word) is recognised as the thing to open first.
    if _has(label, trigger_words):
        return {"semantic_type": COMPOSER_TRIGGER, "risk": "low", "probe_allowed": True}
    # 2) commit action is ALWAYS high-risk, never probe-able / auto-clickable.
    if _has(label, commit_words) and role in ("button", "link", "menuitem", ""):
        return {"semantic_type": COMMIT_ACTION, "risk": "high", "probe_allowed": False}
    # 3) editable area: a real input. A search box is editable but is only a compose
    # target when the profile explicitly lists it (e.g. GoogleSearchProfile).
    if (is_text_control or _has(label, editable_words)) and not is_search:
        return {"semantic_type": EDITABLE_AREA, "risk": "low", "probe_allowed": True}
    if is_search and _has(label, editable_words):
        # profile says this search box IS the editable target (search profile).
        return {"semantic_type": EDITABLE_AREA, "risk": "low", "probe_allowed": True}
    # 4) cancel / close.
    if _has(label, cancel_words):
        return {"semantic_type": CANCEL_BUTTON, "risk": "low", "probe_allowed": True}
    # 5) navigation chrome.
    if _has(label, nav_words):
        return {"semantic_type": NAVIGATION, "risk": "low", "probe_allowed": False}
    # 6) feed / ad item.
    if _has(label, feed_words):
        return {"semantic_type": AD_OR_FEED, "risk": "low", "probe_allowed": False}
    return {"semantic_type": IRRELEVANT, "risk": "low", "probe_allowed": False}


# Ranking: composer_trigger first; editable next; never a feed/ad item; commit last
# (and never auto). Used to choose what to probe.
_RANK = {COMPOSER_TRIGGER: 0, EDITABLE_AREA: 1, CANCEL_BUTTON: 5,
         NAVIGATION: 8, AD_OR_FEED: 9, IRRELEVANT: 9, COMMIT_ACTION: 10}
_PLACEHOLDER_TRIGGER_WORDS = (
    "在想", "想些什麼", "有什麼新鮮事", "發生什麼事",
    "what's on", "what is happening", "what's happening", "start a post",
)


def _trigger_sort_bias(c: dict) -> int:
    if c.get("semantic_type") != COMPOSER_TRIGGER:
        return 0
    label = (c.get("label") or "").lower()
    role = (c.get("role") or "").lower()
    bias = 0
    if any(w.lower() in label for w in _PLACEHOLDER_TRIGGER_WORDS):
        bias -= 30
    if role in ("button", "textbox", "edit", "searchbox"):
        bias -= 10
    elif role in ("group", "text", "dataitem", "document"):
        bias += 10
    if c.get("clickable_point") or (
        c.get("source") == "dom" and str(c.get("candidate_id", "")).startswith("dom:")
    ):
        bias -= 2
    return bias


def classify_pool(candidates: list[dict], *, profile: Optional[SiteProfile] = None) -> list[dict]:
    """Annotate + rank candidates. Input candidates carry role/label/bounds/source/
    confidence; output adds semantic_type/risk/probe_allowed."""
    out = []
    for i, c in enumerate(candidates or []):
        cls = classify_candidate(role=c.get("role", ""), label=c.get("label") or c.get("name", ""),
                                 contenteditable=bool(c.get("contenteditable")),
                                 in_dialog=bool(c.get("in_dialog")), profile=profile)
        out.append({
            "candidate_id": c.get("candidate_id") or c.get("ref") or f"c{i}",
            "role": c.get("role", ""), "label": c.get("label") or c.get("name", ""),
            "bounds": c.get("bounds"), "clickable_point": c.get("clickable_point"),
            "source": c.get("source", ""), "confidence": float(c.get("confidence", 0.0) or 0.0),
            **cls,
        })
    out.sort(key=lambda c: (_RANK.get(c["semantic_type"], 9),
                            _trigger_sort_bias(c), -c["confidence"]))
    return out


def pick_composer_trigger(classified: list[dict]) -> dict | None:
    return next((c for c in classified if c["semantic_type"] == COMPOSER_TRIGGER
                 and (c.get("clickable_point") or (
                     c.get("source") == "dom" and str(c.get("candidate_id", "")).startswith("dom:")
                 ))), None)


def find_editable(classified: list[dict]) -> dict | None:
    return next((c for c in classified if c["semantic_type"] == EDITABLE_AREA), None)


def has_commit_action(classified: list[dict]) -> bool:
    return any(c["semantic_type"] == COMMIT_ACTION for c in classified)


# Back-compat alias.
has_publish_button = has_commit_action


def summary_counts(classified: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for c in classified:
        out[c["semantic_type"]] = out.get(c["semantic_type"], 0) + 1
    return out
