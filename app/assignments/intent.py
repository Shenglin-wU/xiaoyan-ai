"""What the owner says about a standing assignment, read without an AI call.

  建立：「幫我經營 FB 粉專『好宅日常』，每天早上九點發一篇看屋小技巧，給想買房的小家庭看，
         語氣親切，不要提政治，用 D:\\素材\\照片 的照片」
  暫停：「暫停好宅日常」「先停一下脆的經營」
  恢復：「恢復好宅日常」「好宅日常繼續」
  修改：「好宅日常改成每天晚上八點」「語氣改成正式一點」「主題改成社區生活、買房流程」
  停止：「永久停止好宅日常」「不要再經營好宅日常了」
  核准：「好宅日常可以自動發」「核准好宅日常自動發文」
  狀態：「長期任務的狀況」「好宅日常最近發了什麼」

`parse` returns {'action': ..., 'target': name or '', ...fields}; '' action when the
sentence is not about an assignment. The engine applies it (app/assignments/commands).
"""

from __future__ import annotations

import re
from typing import Any

PLATFORM_WORDS = (
    ("youtube", r"youtube|yt\b|油管"),
    ("tiktok", r"tiktok|抖音"),
    ("instagram", r"instagram|ig\b|ＩＧ|哀居"),
    ("threads", r"threads|脆"),
    ("facebook", r"facebook|fb\b|臉書|粉專|粉絲專頁|ＦＢ"),
)
# One destination as it is named in a sentence: a platform, what kind of place on it, and
# its name in quotes - 「FB 粉專『好宅日常』」「IG『haozhai.daily』」「脆」「FB 社團『社區交流』」.
_DEST_RE = re.compile(
    r"(?P<plat>facebook|(?<![a-z])fb(?![a-z])|臉書|ＦＢ|instagram|(?<![a-z])ig(?![a-z])|ＩＧ|哀居|threads|脆"
    r"|粉專|粉絲專頁)"
    r"\s*(?P<kind>粉專|粉絲專頁|個人(?:檔案|頁面|帳號)?|社團)?"
    r"\s*(?:[「『\"“](?P<name>[^」』\"”]{1,80})[」』\"”])?", re.I)
_DEST_PLATFORM = {"facebook": "facebook", "fb": "facebook", "臉書": "facebook", "ｆｂ": "facebook",
                  "粉專": "facebook", "粉絲專頁": "facebook", "instagram": "instagram", "ig": "instagram",
                  "ｉｇ": "instagram", "哀居": "instagram", "threads": "threads", "脆": "threads"}
_MANAGE_RE = re.compile(r"經營|管理|幫我顧|負責|代管|每天幫我發|每天發")
# 「每天幫我的 Facebook 粉絲專頁準備並發布一篇文章」 hands the account over just as 「幫我經營」
# does (Phase 3, 2026-12-09): a repeat, then posting. One post asked for once is not this.
_DAILY_POST_RE = re.compile(r"(?:每天|天天|每日|每週|每周|每個?禮拜|每個?星期).{0,40}?"
                            r"(?:發布|發佈|發表|發文|發一[篇則]|貼一[篇則]|po\s*一?[篇則文])", re.I)
# ... and it is ASKED of 小言: 「我每天都在 Facebook 發文」 is the owner talking about themselves.
_ASKED_OF_XIAOYAN_RE = re.compile(r"幫我|替我|幫忙|請你?|麻煩|要你|讓你|交給你|你(?:來|就|幫)")
# The owner asked for the posts to GO OUT (not only to be prepared): setting the assignment
# up and authorising it to publish are then one question, asked once.
_PUBLISH_WORD_RE = re.compile(r"發布|發佈|發表|發出去|自動發|直接發|po\s*出去", re.I)
_NO_PUBLISH_RE = re.compile(r"(?:先)?(?:不要|別|不用|不必)(?:自動)?(?:發布|發佈|發表|發出去|發)|(?:先)?給我看|我看過再")
# Words that say 「a post」 and nothing about what it is about.
_NOT_A_TOPIC_RE = re.compile(r"^(?:一?[篇則]?(?:文章|貼文|內容|東西|文|動態)|文章|貼文)?$")
# A Page / account name may be long (30 characters cut real Page names off, 2026-12-13).
_NAME_RE = re.compile(r"[「『\"“]([^」』\"”]{1,80})[」』\"”]")
_AVOID_RE = re.compile(r"(?:不要|別|避免|避開|不能)(?:提到?|寫|碰|講|談|發)?([^，,。；;！!]{1,20})")
_STYLE_RE = re.compile(r"(?:語氣|風格|口吻|調性)(?:要|是|用|改成|改為)?([^，,。；;！!]{1,12})")
_AUDIENCE_RE = re.compile(r"(?:給|針對|對象是|受眾是|寫給)([^，,。；;！!]{1,20}?)(?:看|$|[，,。])")
_TOPIC_RE = re.compile(r"(?:發一篇|發|分享|寫|主題(?:是|改成|改為)?|內容(?:是|改成)?|關於)([^，,。；;！!]{2,30})")
_MEDIA_WORD_RE = re.compile(r"照片|圖片|圖|影片|短影音")
_PAUSE_RE = re.compile(r"暫停|先停|停一下|先不要發|休息一下")
_RESUME_RE = re.compile(r"恢復|繼續(?:經營|發)?|重新開始")
_STOP_RE = re.compile(r"永久停止|不要再(?:經營|發|管)|結束(?:經營)?|取消(?:經營|這個長期任務|長期任務)|停止經營|刪掉這個任務")
_APPROVE_RE = re.compile(r"可以自動發|核准(?:.*)?自動發|自動發布?(?:吧|也可以|沒關係)|不用(?:每篇)?問我(?:就)?(?:直接)?發")
_REVOKE_RE = re.compile(r"(?:不要|別|取消)自動發|每篇都(?:要)?先給我看")
_MODIFY_RE = re.compile(r"改成|改為|換成|調整|改到|改一下")
_UNBIND_RE = re.compile(r"解除綁定|取消綁定|不要綁定")
_BIND_RE = re.compile(r"綁定|綁到|綁在")
_URL_RE = re.compile(r"https?://[^\s，。；、」』\"'）)]+")
_STATUS_RE = re.compile(r"狀況|狀態|進度|發了什麼|有哪些長期任務|長期任務(?:清單|列表)?$")


def platform_of(text: str) -> str:
    low = (text or "").lower()
    for key, pattern in PLATFORM_WORDS:
        if re.search(pattern, low, re.I):
            return key
    return ""


def destinations(text: str) -> list[dict[str, str]]:
    """Every destination the sentence names, in order: {platform, kind, account}. Two
    mentions of the same platform, kind and name are one destination."""
    out: list[dict[str, str]] = []
    # A platform word INSIDE a quoted name is part of the name (「示範-E1_ig_avatar」 made an
    # Instagram destination, 2026-12-13), never a destination of its own.
    quoted = [q.span(1) for q in _NAME_RE.finditer(text or "")]
    for m in _DEST_RE.finditer(text or ""):
        if any(a <= m.start("plat") < b for a, b in quoted):
            continue
        word = m.group("plat").lower()
        platform = _DEST_PLATFORM.get(word, "")
        if not platform:
            continue
        kind_word = (m.group("kind") or ("粉專" if word in ("粉專", "粉絲專頁") else "")) or ""
        if platform == "facebook":
            kind = "group" if "社團" in kind_word else "profile" if kind_word.startswith("個人") else "page"
        else:
            kind = "account"
        d = {"platform": platform, "kind": kind, "account": (m.group("name") or "").strip()}
        if d not in out:
            out.append(d)
    return out


def _schedule(text: str) -> dict[str, Any]:
    from app.agent import routine_intent

    # Only a real time of day: 「正式一點」「多一點」 is not one o'clock.
    names_a_time = re.search(r"早上|上午|中午|下午|晚上|傍晚|凌晨|半夜|\d{1,2}\s*[:：點時]|"
                             r"(?:每天|天天|每週.{0,6}|每個?禮拜.{0,6})[一二三四五六七八九十兩]{1,3}點", text)
    times = routine_intent.extract_times(text) if names_a_time else []
    days, _, _ = routine_intent.weekly_span(text)
    out: dict[str, Any] = {}
    if times:
        out["times"] = times
    if days and not re.search(r"每天|天天", text):
        out["weekdays"] = days
    return out


def _clean(s: str) -> str:
    return re.sub(r"^(?:的|是|要|用|為|成)", "", (s or "").strip()).strip("「」『』 ")


def _list(s: str) -> list[str]:
    return [x for x in (p.strip() for p in re.split(r"[、,，和跟及/]", s or "")) if x]


def details(text: str) -> dict[str, Any]:
    """Every detail the sentence gives (for create and modify)."""
    from app.files import path_text

    out: dict[str, Any] = {}
    platform = platform_of(text)
    if platform:
        out["platform"] = platform
    m = _NAME_RE.search(text or "")
    if m:
        out["account"] = m.group(1).strip()
    sched = _schedule(text)
    if sched:
        out["schedule"] = sched
    m = _STYLE_RE.search(text)
    if m and _clean(m.group(1)):
        out["style"] = _clean(m.group(1))
    m = _AUDIENCE_RE.search(text)
    if m and _clean(m.group(1)):
        out["audience"] = _clean(m.group(1))
    avoid = [w for m in _AVOID_RE.finditer(text) for w in _list(_clean(m.group(1)))]
    avoid = [w for w in avoid if w and not re.search(r"自動發|問我|再經營", w)]
    if avoid:
        out["avoid"] = avoid
    folders = [p for p in path_text.find(text)]
    if folders:
        out["media_folders"] = folders
    if re.search(r"影片|短影音", text):
        out["media_kind"] = "video"
    elif re.search(r"照片|圖片|配圖", text):
        out["media_kind"] = "image"
    m = None
    for cand in _TOPIC_RE.finditer(text):
        topic = _clean(cand.group(1))
        topic = re.sub(r"^[布佈表](?=一?[篇則]|文|$)", "", topic)          # 發布／發佈／發表 are one word
        topic = re.sub(r"^(?:一篇|篇|一則|則)", "", topic)
        topic = re.sub(r"^(?:關於|有關|跟|和)", "", topic)
        topic = re.split(r"(?:給|針對|語氣|風格|，|用\s*[A-Za-z]:)", topic)[0].strip()
        topic = re.sub(r"(?:有關|相關)?的?(?:文章|貼文|內容|動態)$", "", topic).strip()
        if (topic and not _NOT_A_TOPIC_RE.match(topic) and not _MEDIA_WORD_RE.fullmatch(topic)
                and not re.search(r"\d|點", topic) and not _MANAGE_RE.search(topic)):
            out["topics"] = _list(topic)
            break
    return out


def hands_over(text: str) -> bool:
    """Does the sentence hand a social account to 小言 to keep posting on?"""
    t = text or ""
    daily = bool(_DAILY_POST_RE.search(t) and _ASKED_OF_XIAOYAN_RE.search(t))
    return bool((_MANAGE_RE.search(t) or daily) and (platform_of(t) or "社群" in t))


def asks_to_publish(text: str) -> bool:
    """The owner's own words ask for the posts to be published (not only prepared)."""
    t = text or ""
    return bool(_PUBLISH_WORD_RE.search(t)) and not _NO_PUBLISH_RE.search(t)


# How long the permission to publish lasts when the owner says so: 「先做一個月」「為期兩週」
# 「接下來三個月」. A length that only describes the schedule (每週一三五) is not this.
_FOR_HOW_LONG_RE = re.compile(r"(?:先做|先試|為期|持續|接下來|未來|授權|試)\s*(\d+|[一二兩三四五六七八九十]+)\s*"
                              r"(個月|週|周|個?禮拜|個?星期|天)")
DEFAULT_AUTHORIZED_DAYS = 30
MAX_AUTHORIZED_DAYS = 90


def authorized_days(text: str) -> int:
    """How many days the permission to publish is asked for (said, else the default; never
    more than MAX_AUTHORIZED_DAYS - a standing permission is renewed, not open-ended)."""
    from app.agent import zh_numbers

    m = _FOR_HOW_LONG_RE.search(text or "")
    if not m:
        return DEFAULT_AUTHORIZED_DAYS
    try:
        n = int(m.group(1)) if m.group(1).isdigit() else int(zh_numbers.to_int(m.group(1)) or 0)
    except Exception:  # noqa: BLE001 - not a number: the default
        n = 0
    days = n * (30 if "月" in m.group(2) else 1 if m.group(2) == "天" else 7)
    return max(1, min(days, MAX_AUTHORIZED_DAYS)) if n else DEFAULT_AUTHORIZED_DAYS


def create_for(text: str, platform: str = "") -> dict[str, Any]:
    """The sentence as a hand-over, for a caller that already knows it is one (the chat's
    routine reader, which found the platform in what was said a moment ago)."""
    t = (text or "").strip()
    found = _create(t, (_NAME_RE.search(t).group(1).strip() if _NAME_RE.search(t) else ""))
    if platform and not found.get("platform"):
        found["platform"] = platform
        found.setdefault("destination_kind", "page" if platform == "facebook" else "account")
    return found


def _create(t: str, target: str) -> dict[str, Any]:
    found = {"action": "create", "target": target, "text": t, **details(t)}
    named = destinations(t)
    if len(named) >= 2:
        found["destinations"] = named
    elif named:
        found["destination_kind"] = named[0]["kind"]
    if asks_to_publish(t):
        found["authorize_publish"] = True
    return found


def parse(text: str) -> dict[str, Any]:
    t = (text or "").strip()
    if not t:
        return {"action": ""}
    target = (_NAME_RE.search(t).group(1).strip() if _NAME_RE.search(t) else "")
    if _STATUS_RE.search(t) and not _MANAGE_RE.search(t.replace("長期任務", "")):
        return {"action": "status", "target": target}
    if _STOP_RE.search(t):
        return {"action": "stop", "target": target, "text": t}
    if _UNBIND_RE.search(t):
        return {"action": "unbind", "target": target, "text": t}
    if _BIND_RE.search(t):
        # Tying a destination to its page: the address the owner gives is looked at first.
        url = _URL_RE.search(t)
        return {"action": "bind", "target": target, "text": t, "url": url.group(0) if url else ""}
    if _DAILY_POST_RE.search(t) and hands_over(t):
        # A whole hand-over sentence that also says how its posts go out (「…先不要自動發」,
        # 「…可以自動發」) sets the assignment up; it is not a change to an existing one.
        return _create(t, target)
    if _REVOKE_RE.search(t):
        return {"action": "revoke", "target": target, "text": t}
    if _APPROVE_RE.search(t):
        return {"action": "approve", "target": target, "text": t}
    if hands_over(t):
        return _create(t, target)
    if _PAUSE_RE.search(t):
        return {"action": "pause", "target": target, "text": t}
    if _RESUME_RE.search(t):
        return {"action": "resume", "target": target, "text": t}
    if _MODIFY_RE.search(t):
        found = details(t)
        found.pop("account", None)
        if found:
            return {"action": "modify", "target": target, "text": t, **found}
    return {"action": ""}
